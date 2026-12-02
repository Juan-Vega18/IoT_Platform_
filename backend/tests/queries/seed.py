"""Siembra de evidencia coherente con ADR-004 para los tests de la API de consultas.

Inserta por el camino normal (sin desactivar triggers): fila cruda, observación y
fijación única de ``raw_messages.observation_id``, como hará el worker (T2.6).
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

GENERIC_ENV_SCHEMA = {
    "type": "object",
    "properties": {
        "temperature_c": {"type": ["number", "null"]},
        "relative_humidity_pct": {"type": ["number", "null"]},
        "sensor_status": {"enum": ["OK", "READ_ERROR"]},
    },
}


def sha(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def setup_catalog(conn: psycopg.Connection) -> None:
    schema = json.dumps(GENERIC_ENV_SCHEMA).encode()
    conn.execute(
        "INSERT INTO tenants (tenant_id, name) VALUES ('lab-a', 'Lab A'), ('lab-b', 'Lab B')"
    )
    conn.execute(
        "INSERT INTO device_types (device_type_id, version, data_schema, schema_sha256) "
        "VALUES ('generic-env', 1, %s, %s)",
        (Jsonb(GENERIC_ENV_SCHEMA), sha(schema)),
    )
    conn.execute(
        "INSERT INTO users (email, password_hash) VALUES "
        "('ana@lab-a.test', 'x'), ('beto@lab-b.test', 'x'), ('inactivo@lab-a.test', 'x')"
    )
    conn.execute("UPDATE users SET is_active = false WHERE email = 'inactivo@lab-a.test'")
    conn.execute(
        """
        INSERT INTO tenant_members (tenant_id, user_id, role)
        SELECT 'lab-a', user_id, 'viewer' FROM users WHERE email = 'ana@lab-a.test'
        UNION ALL
        SELECT 'lab-b', user_id, 'owner' FROM users WHERE email = 'beto@lab-b.test'
        UNION ALL
        SELECT 'lab-a', user_id, 'owner' FROM users WHERE email = 'inactivo@lab-a.test'
        """
    )
    conn.execute(
        "INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version) VALUES "
        "('lab-a-node-001', 'lab-a', 'generic-env', 1), "
        "('lab-a-node-002', 'lab-a', 'generic-env', 1), "
        "('lab-b-node-001', 'lab-b', 'generic-env', 1)"
    )


def envelope(
    node: str,
    boot: int,
    seq: int,
    data: dict[str, Any],
    *,
    source: str = "NTP",
    device_utc: datetime | None = None,
    delivery: str = "LIVE",
    firmware: str = "ref-1.0.0",
) -> dict[str, Any]:
    time: dict[str, Any] = {"source": source, "uptime_ms": 1000 * seq}
    if source != "NONE":
        time["device_utc"] = (device_utc or T0).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {
        "schema_version": "1.0",
        "message_type": "telemetry",
        "device_type": {"id": "generic-env", "version": 1},
        "node": {"id": node, "boot_counter": boot, "firmware": firmware, "reset_reason": "POWERON"},
        "sampling": {"sample_sequence": seq},
        "time": time,
        "delivery": {"type": delivery},
        "data": data,
    }


def _raw(
    conn: psycopg.Connection,
    tenant: str,
    node: str,
    payload: bytes,
    received: datetime,
    *,
    status: str,
    classification: str | None,
    boot: int | None,
    seq: int | None,
    observation_id: int | None = None,
    rejection_code: str | None = None,
    dup: bool = False,
    topic_node: str | None = None,
) -> int:
    row = conn.execute(
        """
        INSERT INTO raw_messages (server_received_at, receiver_id, broker_id, topic, mqtt_qos,
            mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size, validation_status,
            rejection_code, rejection_detail, node_id, boot_counter, sample_sequence,
            classification, observation_id)
        VALUES (%s, 'worker-1', 'mosquitto-test', %s, 1, false, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s)
        RETURNING raw_message_id
        """,
        (
            received,
            f"iot/v1/{tenant}/{topic_node or node}/telemetry",
            dup,
            payload,
            sha(payload),
            len(payload),
            status,
            rejection_code,
            Jsonb({"detail": "test"}) if rejection_code else None,
            node if status == "ACCEPTED" or topic_node is None else None,
            boot,
            seq,
            classification,
            observation_id,
        ),
    ).fetchone()
    assert row is not None
    return int(row[0])


def observation(
    conn: psycopg.Connection,
    tenant: str,
    node: str,
    boot: int,
    seq: int,
    data: dict[str, Any],
    *,
    received: datetime,
    classification: str = "NEW",
    source: str = "NTP",
    device_utc: datetime | None = None,
    delivery: str = "LIVE",
    device_type: str = "generic-env",
) -> tuple[int, int]:
    """Crea la recepción canónica y su observación. Devuelve (observation_id, raw_id)."""
    env = envelope(node, boot, seq, data, source=source, device_utc=device_utc, delivery=delivery)
    env["device_type"]["id"] = device_type
    payload = json.dumps(env, separators=(",", ":")).encode()
    raw_id = _raw(
        conn,
        tenant,
        node,
        payload,
        received,
        status="ACCEPTED",
        classification=classification,
        boot=boot,
        seq=seq,
    )
    quality = {
        "NTP": "SYNCED",
        "GPS": "SYNCED",
        "RTC": "UNSYNCED",
        "ESTIMATED": "UNSYNCED",
        "NONE": "NO_DEVICE_TIME",
    }[source]
    dev = None if source == "NONE" else (device_utc or T0)
    obs_sha = sha(
        json.dumps(
            {k: env[k] for k in ("node", "sampling", "time", "data")}, sort_keys=True
        ).encode()
    )
    row = conn.execute(
        """
        INSERT INTO observations (node_id, boot_counter, sample_sequence, first_raw_message_id,
            device_type_id, device_type_version, schema_version, delivery_type, time_source,
            time_quality, device_utc_raw, device_utc, device_uptime_ms, time_uncertainty_ms,
            server_received_at, observation_sha256, data)
        VALUES (%s, %s, %s, %s, %s, 1, '1.0', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING observation_id
        """,
        (
            node,
            boot,
            seq,
            raw_id,
            device_type,
            delivery,
            source,
            quality,
            env["time"].get("device_utc"),
            dev,
            1000 * seq,
            5.0 if dev else None,
            received,
            obs_sha,
            Jsonb(data),
        ),
    ).fetchone()
    assert row is not None
    obs_id = int(row[0])
    conn.execute(
        "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s", (obs_id, raw_id)
    )
    return obs_id, raw_id


def reception(
    conn: psycopg.Connection,
    tenant: str,
    node: str,
    boot: int,
    seq: int,
    data: dict[str, Any],
    observation_id: int,
    *,
    received: datetime,
    classification: str,
) -> int:
    """Recepción DUPLICATED o IDENTITY_CONFLICT enlazada a la observación canónica."""
    payload = json.dumps(
        envelope(node, boot, seq, data, delivery="BACKLOG"), separators=(",", ":")
    ).encode()
    return _raw(
        conn,
        tenant,
        node,
        payload,
        received,
        status="ACCEPTED",
        classification=classification,
        boot=boot,
        seq=seq,
        observation_id=observation_id,
        dup=True,
    )


def rejected(
    conn: psycopg.Connection,
    tenant: str,
    node: str | None,
    payload: bytes,
    *,
    received: datetime,
    code: str,
    topic_node: str | None = None,
) -> int:
    return _raw(
        conn,
        tenant,
        node or "",
        payload,
        received,
        status="REJECTED",
        classification=None,
        boot=None,
        seq=None,
        rejection_code=code,
        topic_node=topic_node,
    )


def audit(
    conn: psycopg.Connection,
    event_type: str,
    severity: str,
    *,
    node: str | None = None,
    tenant: str | None = None,
    actor_type: str = "worker",
    actor_id: str = "worker-1",
    details: dict[str, Any] | None = None,
    observation_id: int | None = None,
    occurred_at: datetime | None = None,
) -> None:
    if occurred_at is not None:
        # Solo en tests: el trigger de ADR-006 fuerza occurred_at = clock_timestamp().
        # Para fechar un evento en el pasado se desactivan los triggers en esta sentencia
        # (session_replication_role exige superusuario; la API nunca lo hace).
        conn.execute("SET session_replication_role = replica")
    conn.execute(
        "INSERT INTO audit_events (actor_type, actor_id, event_type, severity, tenant_id, node_id,"
        " observation_id, details, occurred_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, clock_timestamp()))",
        (
            actor_type,
            actor_id,
            event_type,
            severity,
            tenant,
            node,
            observation_id,
            Jsonb(details or {}),
            occurred_at,
        ),
    )
    if occurred_at is not None:
        conn.execute("SET session_replication_role = DEFAULT")


SERIES_N = 600


def series_value(seq: int) -> float:
    """Valores con extremos conocidos: mínimo -50 en seq 123, máximo 150 en seq 456."""
    if seq == 123:
        return -50.0
    if seq == 456:
        return 150.0
    return float(seq % 50)


def seed_standard(conn: psycopg.Connection) -> dict[str, Any]:
    """Escenario metrológico pequeño y conocido.

    lab-a-node-001
      boot 1: seq 0,1,2,4,5,3(OUT_OF_ORDER),7  → falta 6 (y el 3 se rellenó)
              seq 1 duplicado, seq 2 con conflicto de identidad
              seq 5 sin reloj (NONE)
      boot 2: empieza en seq 2 (GAP inicial: faltan 0..1), seq 2,3
      2 rechazos: uno con nodo, otro con nodo desconocido en el topic de lab-a
    lab-b-node-001: boot 1 seq 0..2 (otro tenant)
    """
    setup_catalog(conn)
    ids: dict[str, Any] = {}
    a, n = "lab-a", "lab-a-node-001"
    t = T0
    plan = [
        (1, 0, "NEW"),
        (1, 1, "NEW"),
        (1, 2, "NEW"),
        (1, 4, "GAP"),
        (1, 5, "NEW"),
        (1, 3, "OUT_OF_ORDER"),
        (1, 7, "GAP"),
        (2, 2, "GAP"),
        (2, 3, "NEW"),
    ]
    for i, (boot, seq, cl) in enumerate(plan):
        received = t + timedelta(seconds=10 * i)
        source = "NONE" if (boot, seq) == (1, 5) else "NTP"
        dev = received - timedelta(milliseconds=250)
        obs_id, raw_id = observation(
            conn,
            a,
            n,
            boot,
            seq,
            {"temperature_c": 20.0 + i, "relative_humidity_pct": 40 + i},
            received=received,
            classification=cl,
            source=source,
            device_utc=dev,
            delivery="BACKLOG" if cl == "OUT_OF_ORDER" else "LIVE",
        )
        ids[(boot, seq)] = (obs_id, raw_id)
    ids["dup"] = reception(
        conn,
        a,
        n,
        1,
        1,
        {"temperature_c": 21.0, "relative_humidity_pct": 41},
        ids[(1, 1)][0],
        received=t + timedelta(minutes=5),
        classification="DUPLICATED",
    )
    ids["conflict"] = reception(
        conn,
        a,
        n,
        1,
        2,
        {"temperature_c": 99.9},
        ids[(1, 2)][0],
        received=t + timedelta(minutes=6),
        classification="IDENTITY_CONFLICT",
    )
    ids["rej_node"] = rejected(
        conn, a, n, b'{"schema_version":"1.0", "bad":', received=t, code="INVALID_JSON"
    )
    ids["rej_unknown"] = rejected(
        conn,
        a,
        None,
        b"\xff\xfe no utf8",
        received=t,
        code="UNKNOWN_NODE",
        topic_node="lab-a-ghost-9",
    )
    audit(
        conn,
        "SEQUENCE_GAP_DETECTED",
        "WARNING",
        node=n,
        tenant=a,
        details={"boot_counter": 1, "from": 3, "to": 3},
        observation_id=ids[(1, 4)][0],
    )
    audit(
        conn,
        "SEQUENCE_GAP_DETECTED",
        "WARNING",
        node=n,
        tenant=a,
        details={"boot_counter": 1, "from": 6, "to": 6},
        observation_id=ids[(1, 7)][0],
    )
    audit(
        conn,
        "IDENTITY_CONFLICT",
        "CRITICAL",
        node=n,
        tenant=a,
        observation_id=ids[(1, 2)][0],
        details={"boot_counter": 1},
    )
    audit(
        conn,
        "WORKER_DISCONNECTED",
        "WARNING",
        actor_id="worker-1",
        details={"reason": "keepalive"},
        occurred_at=t + timedelta(seconds=31),
    )
    audit(
        conn, "WORKER_CONNECTED", "INFO", actor_id="worker-1", occurred_at=t + timedelta(seconds=55)
    )
    audit(conn, "NODE_CREATED", "INFO", node=n, tenant=a, actor_type="user", actor_id="1")
    # Nodo con una serie larga y conocida para probar la reducción min/max.
    for seq in range(SERIES_N):
        observation(
            conn,
            a,
            "lab-a-node-002",
            1,
            seq,
            {"temperature_c": series_value(seq)},
            received=t + timedelta(seconds=seq),
            device_utc=t + timedelta(seconds=seq),
        )
    for seq in range(3):
        observation(
            conn,
            "lab-b",
            "lab-b-node-001",
            1,
            seq,
            {"temperature_c": 5.0 + seq},
            received=t + timedelta(seconds=seq),
        )
    return ids
