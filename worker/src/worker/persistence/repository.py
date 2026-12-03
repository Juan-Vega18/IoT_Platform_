"""Persistencia por recepción MQTT (ADR-003, ADR-004 y ADR-005)."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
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


class _BatchState:
    """Estado de clasificación de un lote, leído una vez y mantenido en memoria (ADR-009).

    Reproduce _classify sin una consulta por mensaje: lee de una vez lo que
    _classify leería para las identidades del tramo y lo actualiza con cada
    observación nueva del lote. Es válido porque el lote tiene los cerrojos de
    sus nodos desde el principio: nadie más inserta observaciones de esos nodos
    hasta el COMMIT.
    """

    def __init__(self) -> None:
        self.max_seq: dict[tuple[str, int], int] = {}
        self.canonical: dict[tuple[str, int, int], tuple[int, bytes]] = {}
        self.max_boot: dict[str, int] = {}
        self._pairs: set[tuple[str, int]] = set()
        self._keys: set[tuple[str, int, int]] = set()
        self._nodes: set[str] = set()

    def load(self, cur: psycopg.Cursor, identities: Sequence[Identity]) -> None:
        keys = {(i.node_id, i.boot_counter, i.sample_sequence) for i in identities} - self._keys
        pairs = {(n, b) for n, b, _ in keys} - self._pairs
        nodes = {n for n, _ in pairs} - self._nodes
        if pairs:
            cur.execute(
                """SELECT o.node_id, o.boot_counter, max(o.sample_sequence)
                   FROM observations o
                   JOIN unnest(%s::text[], %s::bigint[]) AS p(n, b)
                     ON o.node_id = p.n AND o.boot_counter = p.b
                   GROUP BY o.node_id, o.boot_counter""",
                ([n for n, _ in pairs], [b for _, b in pairs]),
            )
            for node, boot, seq in cur.fetchall():
                self.max_seq[(node, boot)] = seq
            self._pairs |= pairs
        if keys:
            cur.execute(
                """SELECT o.node_id, o.boot_counter, o.sample_sequence,
                          o.observation_id, o.observation_sha256
                   FROM observations o
                   JOIN unnest(%s::text[], %s::bigint[], %s::bigint[]) AS k(n, b, s)
                     ON o.node_id = k.n AND o.boot_counter = k.b AND o.sample_sequence = k.s""",
                ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys]),
            )
            for node, boot, seq, obs_id, digest in cur.fetchall():
                self.canonical[(node, boot, seq)] = (obs_id, bytes(digest))
            self._keys |= keys
        if nodes:
            cur.execute(
                """SELECT node_id, max(boot_counter) FROM observations
                   WHERE node_id = ANY(%s) GROUP BY node_id""",
                (list(nodes),),
            )
            for node, boot in cur.fetchall():
                self.max_boot[node] = boot
            self._nodes |= nodes

    def classify(self, identity: Identity, digest: bytes, delivery: str) -> _Decision:
        node, boot, seq = identity.node_id, identity.boot_counter, identity.sample_sequence
        canonical = self.canonical.get((node, boot, seq))
        if canonical is None:
            last = self.max_seq.get((node, boot))
            expected = 0 if last is None else last + 1
            if seq == expected:
                decision = _Decision("NEW")
            elif seq > expected:
                decision = _Decision(
                    "GAP",
                    events=[
                        ("SEQUENCE_GAP_DETECTED", "WARNING", {"from": expected, "to": seq - 1})
                    ],
                )
            else:
                decision = _Decision(
                    "OUT_OF_ORDER", events=[("OUT_OF_ORDER_RECEIVED", "INFO", {})]
                )
        elif canonical[1] == digest:
            decision = _Decision("DUPLICATED", canonical[0], [("DUPLICATE_RECEIVED", "INFO", {})])
        else:
            hashes = {"canonical_sha256": canonical[1].hex(), "received_sha256": digest.hex()}
            decision = _Decision(
                "IDENTITY_CONFLICT", canonical[0], [("IDENTITY_CONFLICT", "CRITICAL", hashes)]
            )
        max_known = self.max_boot.get(node) if delivery == "LIVE" else None
        if max_known is not None and boot < max_known:
            decision.events.append(
                ("BOOT_REGRESSION", "CRITICAL", {"boot_counter": boot, "max_known": max_known})
            )
        return decision

    def settle(self) -> None:
        for key, (obs_id, digest) in list(self.canonical.items()):
            if isinstance(obs_id, _LazyId):
                self.canonical[key] = (obs_id.resolve(), digest)

    def record(self, identity: Identity, obs_id: int, digest: bytes) -> None:
        node, boot, seq = identity.node_id, identity.boot_counter, identity.sample_sequence
        self.canonical[(node, boot, seq)] = (obs_id, digest)
        last = self.max_seq.get((node, boot))
        self.max_seq[(node, boot)] = seq if last is None else max(last, seq)
        known = self.max_boot.get(node)
        self.max_boot[node] = boot if known is None else max(known, boot)


class _LazyId:
    """Id devuelto por un INSERT enviado en pipeline, leído solo si hace falta."""

    def __init__(self, statement: psycopg.Cursor, column: int) -> None:
        self.statement = statement
        self.column = column
        self._row: tuple[Any, ...] | None = None

    def row(self) -> tuple[Any, ...]:
        if self._row is None:
            row = self.statement.fetchone()
            assert row is not None
            self._row = row
        return self._row

    def resolve(self) -> int:
        return int(self.row()[self.column])


def _identities(items: Sequence["_Prepared"]) -> list[Identity]:
    return [
        item.result.identity
        for item in items
        if isinstance(item.result, Accepted) and item.result.identity is not None
    ]


def _lock_nodes(cur: psycopg.Cursor, nodes: Sequence[str]) -> None:
    """Cerrojo por nodo para todo el lote, en una sentencia y en el orden dado."""
    if len(nodes) == 1:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (nodes[0],))
    elif nodes:
        cur.execute(
            """SELECT count(pg_advisory_xact_lock(hashtextextended(n, 0)))
               FROM (SELECT n FROM unnest(%s::text[]) WITH ORDINALITY AS t(n, i)
                     ORDER BY i) AS ordered""",
            (list(nodes),),
        )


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
    deferred: "_Deferred | None" = None,
) -> int:
    cur.execute(
        """INSERT INTO observations (
               node_id, boot_counter, sample_sequence, first_raw_message_id,
               device_type_id, device_type_version, schema_version, delivery_type, time_source,
               time_quality, device_utc_raw, device_utc, device_uptime_ms, time_uncertainty_ms,
               server_received_at, observation_sha256, data)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           RETURNING observation_id""",
        _observation_params(accepted, identity, digest, received_at, raw_id),
    )
    obs_id = _integer_result(cur)
    _after_observation(cur, accepted, identity, received_at, raw_id, obs_id, deferred)
    return obs_id


def _observation_params(
    accepted: Accepted, identity: Identity, digest: bytes, received_at: datetime,
    raw_id: int | None = None,
) -> tuple[Any, ...]:
    time = accepted.envelope["time"]
    key = (identity.node_id, identity.boot_counter, identity.sample_sequence)
    head = (*key, raw_id) if raw_id is not None else key
    return (
            *head,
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
    )


def _after_observation(
    cur: psycopg.Cursor, accepted: Accepted, identity: Identity, received_at: datetime,
    raw_id: int, obs_id: int, deferred: "_Deferred | None",
) -> None:
    key = (identity.node_id, identity.boot_counter, identity.sample_sequence)
    link = (obs_id, raw_id)
    state = (*key, received_at, obs_id, accepted.delivery_type)
    if deferred is not None:
        deferred.links.append(link)
        deferred.states.append(state)
    else:
        cur.execute(_LINK_RAW, link)
        cur.execute(_UPSERT_STATE, state)


_INSERT_RAW = """INSERT INTO raw_messages (
       server_received_at, receiver_id, broker_id, topic, mqtt_qos, mqtt_retain,
       mqtt_dup, payload, payload_sha256, payload_size, validation_status,
       rejection_code, rejection_detail, node_id, boot_counter, sample_sequence,
       classification, observation_id)
   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
   RETURNING raw_message_id"""


def _raw_params(item: "_Prepared", decision: _Decision) -> tuple[Any, ...]:
    msg, result = item.msg, item.result
    return (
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
        "REJECTED" if isinstance(result, Rejected) else "ACCEPTED",
        result.code if isinstance(result, Rejected) else None,
        item.rejection_detail,
        item.raw_node,
        item.boot,
        item.seq,
        decision.classification,
        decision.observation_id,
    )


_INSERT_RAW_AND_OBSERVATION = """WITH raw AS (
       INSERT INTO raw_messages (
           server_received_at, receiver_id, broker_id, topic, mqtt_qos, mqtt_retain,
           mqtt_dup, payload, payload_sha256, payload_size, validation_status,
           rejection_code, rejection_detail, node_id, boot_counter, sample_sequence,
           classification, observation_id)
       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
       RETURNING raw_message_id)
   INSERT INTO observations (
       node_id, boot_counter, sample_sequence, first_raw_message_id,
       device_type_id, device_type_version, schema_version, delivery_type, time_source,
       time_quality, device_utc_raw, device_utc, device_uptime_ms, time_uncertainty_ms,
       server_received_at, observation_sha256, data)
   SELECT %s, %s, %s, raw.raw_message_id,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
   FROM raw
   RETURNING first_raw_message_id, observation_id"""
_LINK_RAW = "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s"
_LINK_RAW_SET = """UPDATE raw_messages AS r SET observation_id = links.observation_id
           FROM unnest(%s::bigint[], %s::bigint[]) AS links(observation_id, raw_message_id)
           WHERE r.raw_message_id = links.raw_message_id"""
_INSERT_STATE = """INSERT INTO node_state AS s (
               node_id, last_boot_counter, last_sample_sequence, last_seen_at,
               last_observation_id)"""
_UPDATE_STATE = """
           ON CONFLICT (node_id) DO UPDATE SET
               last_boot_counter = excluded.last_boot_counter,
               last_sample_sequence = excluded.last_sample_sequence,
               last_seen_at = excluded.last_seen_at,
               last_observation_id = excluded.last_observation_id"""
_UPSERT_STATE = _INSERT_STATE + " VALUES (%s,%s,%s,%s,%s)" + _UPDATE_STATE + """
           WHERE (s.last_boot_counter = excluded.last_boot_counter
                  AND s.last_sample_sequence < excluded.last_sample_sequence)
              OR (s.last_boot_counter <> excluded.last_boot_counter AND %s = 'LIVE')
              OR s.last_boot_counter < excluded.last_boot_counter"""
_UPSERT_STATE_SET = _INSERT_STATE + """
           SELECT * FROM unnest(%s::text[], %s::bigint[], %s::bigint[],
                                %s::timestamptz[], %s::bigint[])""" + _UPDATE_STATE


@dataclass
class _Deferred:
    """Escrituras que ninguna clasificación posterior del lote lee (ADR-009).

    Se envían juntas antes del COMMIT, en el mismo orden en que se generaron.
    """

    links: list[tuple[int, int]] = field(default_factory=list)
    states: list[tuple[str, int, int, datetime, int, str]] = field(default_factory=list)
    audits: list[tuple[Any, ...]] = field(default_factory=list)

    def flush(self, cur: psycopg.Cursor, *, set_flush: bool) -> None:
        if set_flush:
            if self.links:
                cur.execute(_LINK_RAW_SET, tuple(map(list, zip(*self.links, strict=True))))
            if self.states:
                self._flush_states(cur)
            if self.audits:
                cur.execute(_INSERT_AUDIT_SET, tuple(map(list, zip(*self.audits, strict=True))))
            return
        if self.links:
            cur.executemany(_LINK_RAW, self.links)
        if self.states:
            cur.executemany(_UPSERT_STATE, self.states)
        if self.audits:
            cur.executemany(_INSERT_AUDIT, self.audits)

    def _flush_states(self, cur: psycopg.Cursor) -> None:
        # Todos los cerrojos por nodo ya están tomados. Reproduce _UPSERT_STATE
        # en orden: un LIVE de otro boot puede hacer retroceder la proyección.
        nodes = list({row[0] for row in self.states})
        cur.execute(
            """SELECT node_id, last_boot_counter, last_sample_sequence
               FROM node_state WHERE node_id = ANY(%s)""",
            (nodes,),
        )
        current = {node: (boot, seq) for node, boot, seq in cur.fetchall()}
        changed: dict[str, tuple[str, int, int, datetime, int]] = {}
        for node, boot, seq, received_at, obs_id, delivery in self.states:
            previous = current.get(node)
            if previous is not None:
                last_boot, last_seq = previous
                if boot == last_boot and seq <= last_seq:
                    continue
                if boot < last_boot and delivery != "LIVE":
                    continue
            current[node] = (boot, seq)
            changed[node] = (node, boot, seq, received_at, obs_id)
        if changed:
            cur.execute(_UPSERT_STATE_SET, tuple(map(list, zip(*changed.values(), strict=True))))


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
    deferred: _Deferred | None = None,
) -> None:
    params = (actor, event, severity, Jsonb(details), tenant, node, raw_id, obs_id)
    if deferred is not None:
        deferred.audits.append(params)
    else:
        cur.execute(_INSERT_AUDIT, params)


_AUDIT_COLUMNS = """INSERT INTO audit_events (actor_type, actor_id, event_type, severity, details,
                                     tenant_id, node_id, raw_message_id, observation_id)"""
_INSERT_AUDIT = _AUDIT_COLUMNS + " VALUES ('worker',%s,%s,%s,%s,%s,%s,%s,%s)"
_INSERT_AUDIT_SET = _AUDIT_COLUMNS + """
           SELECT 'worker', actor, event, severity, details, tenant, node, raw_id, obs_id
           FROM unnest(%s::text[], %s::text[], %s::text[], %s::jsonb[], %s::text[],
                       %s::text[], %s::bigint[], %s::bigint[]) WITH ORDINALITY
                AS events(actor, event, severity, details, tenant, node, raw_id, obs_id, pos)
           ORDER BY pos"""


def _raw_counter(value: int | None) -> int | None:
    # Un contador rechazado puede exceder BIGINT. Sus bytes originales se conservan.
    return value if value is not None and -(2**63) <= value < 2**63 else None


def _pg_text(value: str) -> str:
    # JSON admite NUL y sustitutos Unicode aislados que TEXT y JSONB no representan.
    return value.replace("\0", r"\u0000").encode("utf-8", "backslashreplace").decode("utf-8")


def _topic_node(topic: str) -> str | None:
    """Nodo del topic v1 (iot/v1/<tenant>/<nodo>/<tipo>) para tomar su cerrojo pronto."""
    parts = topic.split("/")
    if len(parts) == 5 and parts[0] == "iot" and parts[1] == "v1" and parts[3]:
        return parts[3]
    return None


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
        defer_writes: bool = True,
        overlap_chunk: int = 0,
        combine_inserts: bool = False,
        batch_classify: bool = False,
        pipeline: bool = False,
        set_flush: bool = False,
    ) -> None:
        self._pipeline = pipeline
        self._set_flush = set_flush
        self._batch_classify = batch_classify
        self._combine_inserts = combine_inserts
        self._conninfo = conninfo
        self._defer_writes = defer_writes
        self._overlap_chunk = overlap_chunk
        self._pool: ThreadPoolExecutor | None = None
        self._registry = registry
        self._receiver_id = receiver_id
        self._broker_id = broker_id
        self._max_bytes = max_payload_bytes
        self._conn: psycopg.Connection | None = None
        self._lock = Lock()

    def close(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        registry_close = getattr(self._registry, "close", None)
        if callable(registry_close):
            registry_close()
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

        La validación (CPU) del tramo siguiente corre en otro hilo mientras este
        espera a PostgreSQL; no cambia el orden ni el contenido de lo escrito.
        """
        chunk = self._overlap_chunk
        if chunk <= 0 or len(msgs) <= chunk:
            self.write_prepared(self.prepare_batch(msgs))
            return
        chunks = [msgs[i : i + chunk] for i in range(0, len(msgs), chunk)]
        nodes = sorted({node for msg in msgs if (node := _topic_node(msg.topic)) is not None})
        with self._transaction() as cur:
            _lock_nodes(cur, nodes)
            deferred = _Deferred() if self._defer_writes else None
            state = _BatchState() if self._batch_classify else None
            pending = self._executor().submit(self.prepare_batch, chunks[0])
            for index in range(len(chunks)):
                prepared = pending.result()
                if index + 1 < len(chunks):
                    pending = self._executor().submit(self.prepare_batch, chunks[index + 1])
                if state is not None:
                    state.load(cur, _identities(prepared))
                for item in prepared:
                    if item.node is not None and item.node not in nodes:
                        # Nodo del payload distinto del topic (rechazos): cerrojo tardío.
                        cur.execute(
                            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (item.node,)
                        )
                        nodes.append(item.node)
                self._write_all(cur, prepared, deferred, state)
            if deferred is not None:
                deferred.flush(cur, set_flush=self._set_flush)

    def _executor(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ingest-prepare")
        return self._pool

    def prepare_batch(self, msgs: Sequence[ReceivedMessage]) -> list["_Prepared"]:
        """Valida fuera de la transacción."""
        return [self._prepare(msg) for msg in msgs]

    def write_prepared(self, prepared: Sequence["_Prepared"]) -> None:
        """Escribe en una transacción lo que devolvió prepare_batch."""
        nodes = sorted({item.node for item in prepared if item.node is not None})
        with self._transaction() as cur:
            _lock_nodes(cur, nodes)
            deferred = _Deferred() if self._defer_writes else None
            state = _BatchState() if self._batch_classify else None
            if state is not None:
                state.load(cur, _identities(prepared))
            self._write_all(cur, prepared, deferred, state)
            if deferred is not None:
                deferred.flush(cur, set_flush=self._set_flush)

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

    def _write_all(
        self,
        cur: psycopg.Cursor,
        items: Sequence["_Prepared"],
        deferred: _Deferred | None,
        state: _BatchState | None,
    ) -> None:
        if self._pipeline and deferred is not None and state is not None:
            self._write_pipelined(cur, items, deferred, state)
            return
        for item in items:
            self._write(cur, item, deferred, state)

    def _write_pipelined(
        self,
        cur: psycopg.Cursor,
        items: Sequence["_Prepared"],
        deferred: _Deferred,
        state: _BatchState,
    ) -> None:
        """Envía los INSERT del tramo en modo pipeline, sin esperar cada respuesta.

        La clasificación ya no consulta la base (_BatchState), así que solo hace
        falta el id de una observación nueva cuando un mensaje posterior del
        mismo tramo la referencia (DUPLICATED o IDENTITY_CONFLICT): entonces se
        sincroniza hasta ella. El orden de las filas y de la auditoría es el mismo.
        """
        conn = cur.connection
        sent: list[tuple[_Prepared, _Decision, _LazyId, bool]] = []
        with conn.pipeline():
            for item in items:
                msg, result, digest = item.msg, item.result, item.digest
                if isinstance(result, Rejected):
                    decision = _Decision(
                        None,
                        events=[("MESSAGE_REJECTED", "WARNING", {"rejection_code": result.code})],
                    )
                elif result.identity is None:
                    decision = _Decision(
                        STATUS_CLASSIFICATION,
                        events=[("STATUS_RECEIVED", "INFO", result.envelope["data"])],
                    )
                else:
                    assert digest is not None
                    decision = state.classify(result.identity, digest, result.delivery_type)
                if isinstance(decision.observation_id, _LazyId):
                    decision.observation_id = decision.observation_id.resolve()
                raw_params = _raw_params(item, decision)
                statement = conn.cursor()
                new_observation = (
                    isinstance(result, Accepted)
                    and result.identity is not None
                    and decision.observation_id is None
                )
                if new_observation:
                    assert isinstance(result, Accepted) and result.identity is not None
                    assert digest is not None
                    statement.execute(
                        _INSERT_RAW_AND_OBSERVATION,
                        (
                            *raw_params,
                            *_observation_params(
                                result, result.identity, digest, msg.server_received_at
                            ),
                        ),
                    )
                    handle = _LazyId(statement, 1)
                    state.record(result.identity, handle, digest)  # type: ignore[arg-type]
                else:
                    statement.execute(_INSERT_RAW, raw_params)
                    handle = _LazyId(statement, 0)
                sent.append((item, decision, handle, new_observation))
            for item, decision, handle, new_observation in sent:
                row = handle.row()
                raw_id = int(row[0])
                obs_id = decision.observation_id
                result = item.result
                if new_observation:
                    assert isinstance(result, Accepted) and result.identity is not None
                    obs_id = int(row[1])
                    _after_observation(
                        cur, result, result.identity, item.msg.server_received_at, raw_id,
                        obs_id, deferred,
                    )
                for event, severity, details in decision.events:
                    _audit(
                        cur, item.msg.receiver_id, event, severity, details, item.tenant,
                        item.node, raw_id, obs_id, deferred,
                    )
        # Las referencias del estado a este tramo ya tienen su id definitivo.
        state.settle()

    def _write(
        self,
        cur: psycopg.Cursor,
        item: "_Prepared",
        deferred: _Deferred | None = None,
        state: _BatchState | None = None,
    ) -> None:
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
            if state is not None:
                decision = state.classify(result.identity, digest, result.delivery_type)
            else:
                decision = _classify(cur, result.identity, digest, result.delivery_type)
        rejected = isinstance(result, Rejected)
        new_observation = (
            isinstance(result, Accepted) and result.identity is not None
            and decision.observation_id is None
        )
        raw_params = (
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
        )
        if self._combine_inserts and new_observation:
            assert isinstance(result, Accepted) and result.identity is not None
            assert digest is not None
            # raw_messages y observations en una sola sentencia (una ida y vuelta).
            cur.execute(
                _INSERT_RAW_AND_OBSERVATION,
                (*raw_params, *_observation_params(
                    result, result.identity, digest, msg.server_received_at)),
            )
            row = cur.fetchone()
            assert row is not None
            new_raw, new_obs = int(row[0]), int(row[1])
            if state is not None:
                state.record(result.identity, new_obs, digest)
            _after_observation(
                cur, result, result.identity, msg.server_received_at, new_raw, new_obs, deferred
            )
            for event, severity, details in decision.events:
                _audit(
                    cur, msg.receiver_id, event, severity, details, item.tenant, item.node,
                    new_raw, new_obs, deferred,
                )
            return
        cur.execute(
            """INSERT INTO raw_messages (
                   server_received_at, receiver_id, broker_id, topic, mqtt_qos, mqtt_retain,
                   mqtt_dup, payload, payload_sha256, payload_size, validation_status,
                   rejection_code, rejection_detail, node_id, boot_counter, sample_sequence,
                   classification, observation_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               RETURNING raw_message_id""",
            raw_params,
        )
        raw_id = _integer_result(cur)
        obs_id = decision.observation_id
        if isinstance(result, Accepted) and result.identity and obs_id is None:
            assert digest is not None
            obs_id = _store_observation(
                cur, result, result.identity, digest, raw_id, msg.server_received_at, deferred
            )
            if state is not None:
                state.record(result.identity, obs_id, digest)
        for event, severity, details in decision.events:
            _audit(
                cur, msg.receiver_id, event, severity, details, item.tenant, item.node, raw_id,
                obs_id, deferred,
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
