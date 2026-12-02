"""Persistencia por recepción MQTT (ADR-003, ADR-004 y ADR-005)."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from threading import Lock
from typing import Any, Literal

import psycopg
from psycopg.types.json import Jsonb

from worker.contract.fingerprint import observation_sha256
from worker.contract.registry import NodeInfo, Registry
from worker.contract.types import Accepted, Identity, Rejected
from worker.contract.validator import validate
from worker.mqtt.types import ReceivedMessage

# ADR-005: un status aceptado se guarda como NEW sin observación
STATUS_CLASSIFICATION = "NEW"


class _ValidationRegistry:
    """Retiene fallos de infraestructura que validate convertiría en rechazos."""

    def __init__(self, registry: Registry) -> None:
        self.registry = registry
        self.error: Exception | None = None

    def _read[T](self, lookup: Callable[[], T]) -> T:
        try:
            return lookup()
        except Exception as exc:
            self.error = exc
            raise

    def get_node(self, node_id: str) -> NodeInfo | None:
        return self._read(lambda: self.registry.get_node(node_id))

    def get_data_schema(self, device_type_id: str, version: int) -> Mapping[str, Any] | None:
        return self._read(lambda: self.registry.get_data_schema(device_type_id, version))


@dataclass
class _Decision:
    classification: str | None
    observation_id: int | None = None
    events: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)


def _classify(cur: psycopg.Cursor, identity: Identity, digest: bytes, delivery: str) -> _Decision:
    node, boot, seq = identity.node_id, identity.boot_counter, identity.sample_sequence
    cur.execute(
        """SELECT canonical.observation_id, canonical.observation_sha256, boot.expected,
                  CASE WHEN %(live)s THEN (
                      SELECT max(boot_counter) FROM observations WHERE node_id = %(node)s
                  ) END AS max_known
           FROM (SELECT coalesce(max(sample_sequence) + 1, 0) AS expected
                 FROM observations WHERE node_id = %(node)s AND boot_counter = %(boot)s) AS boot
           LEFT JOIN observations AS canonical
               ON canonical.node_id = %(node)s AND canonical.boot_counter = %(boot)s
               AND canonical.sample_sequence = %(seq)s""",
        {"node": node, "boot": boot, "seq": seq, "live": delivery == "LIVE"},
    )
    row = cur.fetchone()
    assert row is not None  # El agregado devuelve una fila incluso en el primer arranque.
    canonical_id, canonical_hash, expected, max_known = row
    if canonical_id is None:
        if seq == expected:
            decision = _Decision("NEW")
        elif seq > expected:
            decision = _Decision(
                "GAP",
                events=[("SEQUENCE_GAP_DETECTED", "WARNING", {"from": expected, "to": seq - 1})],
            )
        else:
            decision = _Decision("OUT_OF_ORDER", events=[("OUT_OF_ORDER_RECEIVED", "INFO", {})])
    elif canonical_hash == digest:
        decision = _Decision("DUPLICATED", canonical_id, [("DUPLICATE_RECEIVED", "INFO", {})])
    else:
        hashes = {"canonical_sha256": canonical_hash.hex(), "received_sha256": digest.hex()}
        decision = _Decision(
            "IDENTITY_CONFLICT", canonical_id, [("IDENTITY_CONFLICT", "CRITICAL", hashes)]
        )

    if max_known is not None and boot < max_known:
        decision.events.append(
            ("BOOT_REGRESSION", "CRITICAL", {"boot_counter": boot, "max_known": max_known})
        )
    return decision


def _integer_result(cur: psycopg.Cursor) -> int:
    row = cur.fetchone()
    assert row is not None
    return int(row[0])


def _store_observation(
    cur: psycopg.Cursor,
    accepted: Accepted,
    identity: Identity,
    digest: bytes,
    raw_id: int,
    received_at: datetime,
) -> int:
    time = accepted.envelope["time"]
    key = (identity.node_id, identity.boot_counter, identity.sample_sequence)
    cur.execute(
        """INSERT INTO observations (
               node_id, boot_counter, sample_sequence, first_raw_message_id,
               device_type_id, device_type_version, schema_version, delivery_type, time_source,
               time_quality, device_utc_raw, device_utc, device_uptime_ms, time_uncertainty_ms,
               server_received_at, observation_sha256, data)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           RETURNING observation_id""",
        (
            *key,
            raw_id,
            accepted.device_type_id,
            accepted.device_type_version,
            accepted.schema_version,
            accepted.delivery_type,
            time["source"],
            accepted.time_quality,
            accepted.device_utc_raw,
            accepted.device_utc,
            time.get("uptime_ms"),
            time.get("uncertainty_ms"),
            received_at,
            digest,
            Jsonb(accepted.envelope["data"]),
        ),
    )
    obs_id = _integer_result(cur)
    cur.execute(
        "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s", (obs_id, raw_id)
    )
    cur.execute(
        """INSERT INTO node_state AS s (
               node_id, last_boot_counter, last_sample_sequence, last_seen_at, last_observation_id)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT (node_id) DO UPDATE SET
               last_boot_counter = excluded.last_boot_counter,
               last_sample_sequence = excluded.last_sample_sequence,
               last_seen_at = excluded.last_seen_at,
               last_observation_id = excluded.last_observation_id
           WHERE (s.last_boot_counter = excluded.last_boot_counter
                  AND s.last_sample_sequence < excluded.last_sample_sequence)
              OR (s.last_boot_counter <> excluded.last_boot_counter AND %s = 'LIVE')
              OR s.last_boot_counter < excluded.last_boot_counter""",
        (*key, received_at, obs_id, accepted.delivery_type),
    )
    return obs_id


def _audit(
    cur: psycopg.Cursor,
    actor: str,
    event: str,
    severity: str,
    details: dict[str, Any],
    tenant: str | None = None,
    node: str | None = None,
    raw_id: int | None = None,
    obs_id: int | None = None,
) -> None:
    cur.execute(
        """INSERT INTO audit_events (actor_type, actor_id, event_type, severity, details,
                                     tenant_id, node_id, raw_message_id, observation_id)
           VALUES ('worker',%s,%s,%s,%s,%s,%s,%s,%s)""",
        (actor, event, severity, Jsonb(details), tenant, node, raw_id, obs_id),
    )


def _raw_counter(value: int | None) -> int | None:
    # Un contador rechazado puede exceder BIGINT. Sus bytes originales se conservan.
    return value if value is not None and -(2**63) <= value < 2**63 else None


def _pg_text(value: str) -> str:
    # JSON admite NUL y sustitutos Unicode aislados que TEXT y JSONB no representan.
    return value.replace("\0", r"\u0000").encode("utf-8", "backslashreplace").decode("utf-8")


@dataclass
class _Prepared:
    """Mensaje validado fuera de la transacción, listo para escribir."""

    msg: ReceivedMessage
    result: Accepted | Rejected
    payload_hash: bytes
    digest: bytes | None = None
    node: str | None = None
    raw_node: str | None = None
    tenant: str | None = None
    boot: int | None = None
    seq: int | None = None
    rejection_detail: Jsonb | None = None


class IngestRepository:
    def __init__(
        self,
        conninfo: str,
        registry: Registry,
        *,
        receiver_id: str,
        broker_id: str,
        max_payload_bytes: int = 16384,
    ) -> None:
        self._conninfo = conninfo
        self._registry = registry
        self._receiver_id = receiver_id
        self._broker_id = broker_id
        self._max_bytes = max_payload_bytes
        self._conn: psycopg.Connection | None = None
        self._lock = Lock()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @contextmanager
    def _transaction(self) -> Iterator[psycopg.Cursor]:
        # Los callbacks de conexión y de mensajes comparten la conexión, nunca la transacción.
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = psycopg.connect(self._conninfo, autocommit=False)
                self._conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
            try:
                with self._conn.transaction(), self._conn.cursor() as cur:
                    yield cur
            finally:
                if self._conn.broken:
                    self._conn.close()
                    self._conn = None

    def handle(self, msg: ReceivedMessage) -> None:
        self.handle_batch([msg])

    def handle_batch(self, msgs: Sequence[ReceivedMessage]) -> None:
        """Guarda los mensajes en orden en una sola transacción (un COMMIT).

        Cada mensaje se clasifica después de insertar los anteriores del lote, así
        que el resultado es el mismo que guardarlos uno a uno. Los cerrojos por
        nodo se toman al principio y en orden para que dos réplicas no se
        bloqueen mutuamente. Si algo falla no se guarda ninguno.
        """
        prepared = [self._prepare(msg) for msg in msgs]
        nodes = sorted({item.node for item in prepared if item.node is not None})
        with self._transaction() as cur:
            for node in nodes:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (node,))
            for item in prepared:
                self._write(cur, item)

    def _prepare(self, msg: ReceivedMessage) -> "_Prepared":
        registry = _ValidationRegistry(self._registry)
        result = validate(msg.topic, msg.payload, registry, max_bytes=self._max_bytes)
        if registry.error is not None:
            raise registry.error
        item = _Prepared(msg, result, sha256(msg.payload).digest())
        if isinstance(result, Rejected):
            payload_node = _pg_text(result.node_id) if result.node_id is not None else None
            item.node = result.topic_node_id or payload_node
            item.raw_node = payload_node if payload_node is not None else result.topic_node_id
            item.boot = _raw_counter(result.boot_counter)
            item.seq = _raw_counter(result.sample_sequence)
            item.rejection_detail = Jsonb(
                {
                    key: _pg_text(value) if isinstance(value, str) else value
                    for key, value in result.detail.items()
                }
            )
            info = self._registry.get_node(item.node) if item.node is not None else None
            item.tenant = info.tenant_id if info else None
        else:
            item.node = item.raw_node = result.topic.node_id
            item.tenant = result.topic.tenant_id  # validado contra el registro
            item.boot = result.envelope["node"]["boot_counter"]
            item.seq = result.identity.sample_sequence if result.identity else None
            if result.identity is not None:
                item.digest = observation_sha256(result.envelope)
        return item

    def _write(self, cur: psycopg.Cursor, item: "_Prepared") -> None:
        msg, result, digest = item.msg, item.result, item.digest
        if isinstance(result, Rejected):
            decision = _Decision(
                None, events=[("MESSAGE_REJECTED", "WARNING", {"rejection_code": result.code})]
            )
        elif result.identity is None:
            decision = _Decision(
                STATUS_CLASSIFICATION,
                events=[("STATUS_RECEIVED", "INFO", result.envelope["data"])],
            )
        else:
            assert digest is not None
            decision = _classify(cur, result.identity, digest, result.delivery_type)
        rejected = isinstance(result, Rejected)
        cur.execute(
            """INSERT INTO raw_messages (
                   server_received_at, receiver_id, broker_id, topic, mqtt_qos, mqtt_retain,
                   mqtt_dup, payload, payload_sha256, payload_size, validation_status,
                   rejection_code, rejection_detail, node_id, boot_counter, sample_sequence,
                   classification, observation_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               RETURNING raw_message_id""",
            (
                msg.server_received_at,
                msg.receiver_id,
                msg.broker_id,
                msg.topic,
                msg.qos,
                msg.retain,
                msg.dup,
                msg.payload,
                item.payload_hash,
                len(msg.payload),
                "REJECTED" if rejected else "ACCEPTED",
                result.code if isinstance(result, Rejected) else None,
                item.rejection_detail,
                item.raw_node,
                item.boot,
                item.seq,
                decision.classification,
                decision.observation_id,
            ),
        )
        raw_id = _integer_result(cur)
        obs_id = decision.observation_id
        if isinstance(result, Accepted) and result.identity and obs_id is None:
            assert digest is not None
            obs_id = _store_observation(
                cur, result, result.identity, digest, raw_id, msg.server_received_at
            )
        for event, severity, details in decision.events:
            _audit(
                cur, msg.receiver_id, event, severity, details, item.tenant, item.node, raw_id,
                obs_id,
            )

    def connection_event(
        self,
        event_type: Literal[
            "WORKER_CONNECTED", "WORKER_DISCONNECTED", "WORKER_STANDBY", "WORKER_LEADER"
        ],
        reason_code: str,
        details: dict[str, Any],
    ) -> None:
        severity = "WARNING" if event_type == "WORKER_DISCONNECTED" else "INFO"
        with self._transaction() as cur:
            _audit(
                cur,
                self._receiver_id,
                event_type,
                severity,
                {
                    **details,
                    "receiver_id": self._receiver_id,
                    "broker_id": self._broker_id,
                    "reason_code": reason_code,
                },
            )
