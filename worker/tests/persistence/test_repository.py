"""Clasificación, conservación de evidencia y atomicidad de la ingesta."""

import json
from dataclasses import replace
from datetime import datetime
from hashlib import sha256

import psycopg
import pytest

from worker.contract.fingerprint import observation_sha256

pytestmark = pytest.mark.integration


def events(db):
    return db.execute(
        """SELECT event_type, severity, details FROM audit_events ORDER BY audit_event_id"""
    ).fetchall()


def state(db):
    return db.execute("SELECT * FROM node_state").fetchall()


def test_new(repo, db, message):
    first = replace(message(), retain=True)
    second = message(1)
    repo.handle(first)
    repo.handle(second)
    assert db.execute(
        """SELECT server_received_at, receiver_id, broker_id, topic, mqtt_qos, mqtt_retain,
                  mqtt_dup, payload, payload_sha256, payload_size, validation_status,
                  rejection_code, rejection_detail, node_id, boot_counter, sample_sequence,
                  classification FROM raw_messages ORDER BY raw_message_id"""
    ).fetchall() == [
        (
            msg.server_received_at,
            msg.receiver_id,
            msg.broker_id,
            msg.topic,
            1,
            msg.retain,
            False,
            msg.payload,
            sha256(msg.payload).digest(),
            len(msg.payload),
            "ACCEPTED",
            None,
            None,
            "node-001",
            5,
            seq,
            "NEW",
        )
        for seq, msg in enumerate([first, second])
    ]
    assert db.execute(
        """SELECT o.node_id, o.boot_counter, o.sample_sequence, device_type_id, device_type_version,
                  schema_version, delivery_type, time_source, time_quality, device_utc_raw,
                  device_utc, device_uptime_ms, time_uncertainty_ms, o.server_received_at,
                  observation_sha256, data FROM observations o JOIN raw_messages r
                  ON o.first_raw_message_id = r.raw_message_id
                  AND o.observation_id = r.observation_id
           ORDER BY o.sample_sequence"""
    ).fetchall() == [
        (
            "node-001",
            5,
            seq,
            "generic-env",
            1,
            "1.0",
            "LIVE",
            "NTP",
            "SYNCED",
            "2026-12-02T12:00:00.030Z",
            datetime.fromisoformat("2026-12-02T12:00:00.030Z"),
            345,
            3.5,
            msg.server_received_at,
            observation_sha256(json.loads(msg.payload)),
            {"temperature_c": 20},
        )
        for seq, msg in enumerate([first, second])
    ]
    assert events(db) == []
    assert db.execute(
        """SELECT s.last_seen_at, o.sample_sequence FROM node_state s
           JOIN observations o ON o.observation_id = s.last_observation_id"""
    ).fetchall() == [(second.server_received_at, 1)]


@pytest.mark.parametrize(("sequences", "gap"), [([0, 3], (1, 2)), ([5], (0, 4))])
def test_gap(repo, db, message, sequences, gap):
    for seq in sequences:
        repo.handle(message(seq))
    assert db.execute(
        "SELECT classification FROM raw_messages ORDER BY raw_message_id DESC LIMIT 1"
    ).fetchone() == ("GAP",)
    assert events(db) == [("SEQUENCE_GAP_DETECTED", "WARNING", {"from": gap[0], "to": gap[1]})]
    assert db.execute(
        """SELECT e.actor_type, e.actor_id, e.tenant_id, e.node_id FROM audit_events e
           JOIN raw_messages r USING (raw_message_id, observation_id)
           JOIN observations o ON o.observation_id = e.observation_id
           WHERE r.sample_sequence = %s""",
        (sequences[-1],),
    ).fetchall() == [("worker", "worker-1", "lab-a", "node-001")]


def test_out_of_order(repo, db, message):
    for seq in (0, 3):
        repo.handle(message(seq))
    before = state(db)
    repo.handle(message(1, delivery="BACKLOG"))
    assert state(db) == before
    assert db.execute(
        "SELECT classification FROM raw_messages WHERE sample_sequence = 1"
    ).fetchone() == ("OUT_OF_ORDER",)
    assert events(db)[-1] == ("OUT_OF_ORDER_RECEIVED", "INFO", {})
    assert db.execute("SELECT first_missing, last_missing FROM missing_sequences").fetchall() == [
        (2, 2)
    ]


@pytest.mark.parametrize("delivery", ["LIVE", "BACKLOG"])
def test_duplicated(repo, db, message, delivery):
    first = message()
    repo.handle(first)
    repo.handle(replace(message(delivery=delivery), dup=True))
    assert db.execute(
        """SELECT r.classification, r.mqtt_dup, o.first_raw_message_id = r.raw_message_id
           FROM raw_messages r JOIN observations o USING (observation_id)
           ORDER BY r.raw_message_id"""
    ).fetchall() == [("NEW", False, True), ("DUPLICATED", True, False)]
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (1,)
    assert events(db) == [("DUPLICATE_RECEIVED", "INFO", {})]


def test_identity_conflict(repo, db, message):
    first, conflict = message(), message(temp=31)
    repo.handle(first)
    original = db.execute("SELECT * FROM observations").fetchall()
    repo.handle(conflict)
    assert db.execute("SELECT * FROM observations").fetchall() == original
    assert db.execute(
        """SELECT classification FROM raw_messages WHERE observation_id = %s
           ORDER BY raw_message_id""",
        (original[0][0],),
    ).fetchall() == [("NEW",), ("IDENTITY_CONFLICT",)]
    assert events(db) == [
        (
            "IDENTITY_CONFLICT",
            "CRITICAL",
            {
                "canonical_sha256": observation_sha256(json.loads(first.payload)).hex(),
                "received_sha256": observation_sha256(json.loads(conflict.payload)).hex(),
            },
        )
    ]


def test_boot_regression(repo, db, message):
    repo.handle(message(boot=5))
    repo.handle(message(boot=3, delivery="BACKLOG"))
    assert state(db)[0][2] == 5
    assert events(db) == []
    repo.handle(message(1, boot=3))
    assert state(db)[0][2:4] == (3, 1)
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (3,)
    regression = ("BOOT_REGRESSION", "CRITICAL", {"boot_counter": 3, "max_known": 5})
    assert events(db) == [regression]
    repo.handle(message(1, boot=3))
    assert events(db)[1:] == [("DUPLICATE_RECEIVED", "INFO", {}), regression]
    repo.handle(message(boot=4, delivery="BACKLOG"))
    assert state(db)[0][2:4] == (4, 0)


@pytest.mark.parametrize(
    ("payload", "code"), [(b' {"x":', "INVALID_JSON"), (b"\x00\xff", "INVALID_UTF8")]
)
def test_rejected(repo, db, message, payload, code):
    repo.handle(replace(message(), payload=payload))
    assert db.execute(
        """SELECT r.payload, r.payload_sha256, r.payload_size, r.validation_status,
                  r.rejection_code, r.rejection_detail->>'path', r.node_id, r.classification,
                  r.observation_id, e.tenant_id, e.node_id, e.observation_id
           FROM raw_messages r JOIN audit_events e USING (raw_message_id)"""
    ).fetchall() == [
        (
            payload,
            sha256(payload).digest(),
            len(payload),
            "REJECTED",
            code,
            "",
            "node-001",
            None,
            None,
            "lab-a",
            "node-001",
            None,
        )
    ]
    assert events(db) == [("MESSAGE_REJECTED", "WARNING", {"rejection_code": code})]


def test_unknown_node(repo, db, message):
    repo.handle(message(node="unknown"))
    assert db.execute(
        """SELECT r.node_id, r.boot_counter, r.sample_sequence, e.tenant_id, e.details
           FROM raw_messages r JOIN audit_events e USING (raw_message_id)"""
    ).fetchall() == [("unknown", 5, 0, None, {"rejection_code": "UNKNOWN_NODE"})]


def test_status(repo, db, message):
    repo.handle(message())
    before = state(db)
    repo.handle(message(status=True, boot=7))
    assert db.execute(
        """SELECT r.validation_status, r.classification, r.node_id, r.boot_counter,
                  r.sample_sequence, r.observation_id, e.observation_id
           FROM raw_messages r JOIN audit_events e USING (raw_message_id)"""
    ).fetchall() == [("ACCEPTED", "NEW", "node-001", 7, None, None, None)]
    assert events(db) == [("STATUS_RECEIVED", "INFO", {"online": False})]
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (1,)
    assert state(db) == before


def test_connection_event(repo, db):
    details = {"session_present": True}
    repo.connection_event("WORKER_CONNECTED", "0", details)
    repo.connection_event("WORKER_DISCONNECTED", "128", {})
    assert (
        db.execute(
            """SELECT actor_type, actor_id, raw_message_id, observation_id, node_id, tenant_id
           FROM audit_events"""
        ).fetchall()
        == [("worker", "worker-1", None, None, None, None)] * 2
    )
    ids = {"receiver_id": "worker-1", "broker_id": "broker-a"}
    assert events(db) == [
        ("WORKER_CONNECTED", "INFO", {**ids, **details, "reason_code": "0"}),
        ("WORKER_DISCONNECTED", "WARNING", {**ids, "reason_code": "128"}),
    ]


def test_reconexion(repo, db, message):
    repo.connection_event("WORKER_CONNECTED", "0", {})
    assert db.execute(
        """SELECT pg_terminate_backend(pid, 3000) FROM pg_stat_activity
           WHERE application_name = 'prueba-ingesta' AND datname = current_database()"""
    ).fetchall() == [(True,)]
    with pytest.raises(psycopg.OperationalError):
        repo.handle(message())
    assert db.execute("SELECT count(*) FROM raw_messages").fetchone() == (0,)
    repo.handle(message())
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (1,)


def test_rollback_al_fallar_auditoria(repo, db, message):
    db.execute("""ALTER TABLE audit_events ADD CONSTRAINT fallo
                  CHECK (event_type <> 'SEQUENCE_GAP_DETECTED')""")
    try:
        with pytest.raises(psycopg.errors.CheckViolation):
            repo.handle(message(5))
        assert db.execute(
            """SELECT (SELECT count(*) FROM raw_messages), (SELECT count(*) FROM observations),
                      (SELECT count(*) FROM node_state), (SELECT count(*) FROM audit_events)"""
        ).fetchone() == (0, 0, 0, 0)
    finally:
        db.execute("ALTER TABLE audit_events DROP CONSTRAINT fallo")
    repo.handle(message(5))
    assert events(db) == [("SEQUENCE_GAP_DETECTED", "WARNING", {"from": 0, "to": 4})]


@pytest.mark.parametrize("lookup", ["get_node", "get_data_schema"])
def test_fallo_del_registro(repo, db, registry, message, monkeypatch, lookup):
    def unavailable(*args):
        raise ConnectionError("Catálogo inaccesible")

    with monkeypatch.context() as patch:
        patch.setattr(registry, lookup, unavailable)
        with pytest.raises(ConnectionError, match="Catálogo inaccesible"):
            repo.handle(message())
    assert db.execute("SELECT count(*) FROM raw_messages").fetchone() == (0,)
    repo.handle(message())
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (1,)


@pytest.mark.parametrize(
    ("node", "raw_node", "code"),
    [("otro", "otro", "ENVELOPE_INVALID"), ("nodo\x00", "node-001", "INVALID_JSON")],
)
def test_identidad_de_rechazo_fuera_de_rango(repo, db, message, node, raw_node, code):
    msg = message(2**65, node=node)
    repo.handle(replace(msg, topic=message().topic))
    assert db.execute(
        """SELECT r.payload, r.node_id, r.boot_counter, r.sample_sequence, e.node_id, e.tenant_id,
                  r.rejection_code FROM raw_messages r JOIN audit_events e USING (raw_message_id)"""
    ).fetchall() == [
        (msg.payload, raw_node, 5, None, "node-001", "lab-a", code)
    ]


def test_auditoria_usa_tenant_del_registro(repo, db, message):
    repo.handle(replace(message(), topic="iot/v1/otro/node-001/telemetry"))
    assert db.execute(
        """SELECT r.rejection_code, r.node_id, e.tenant_id, e.node_id
           FROM raw_messages r JOIN audit_events e USING (raw_message_id)"""
    ).fetchall() == [("TOPIC_TENANT_MISMATCH", "node-001", "lab-a", "node-001")]


def test_sin_reloj(repo, db, message):
    msg = message()
    envelope = json.loads(msg.payload)
    envelope["time"] = {"source": "NONE"}
    repo.handle(replace(msg, payload=json.dumps(envelope).encode()))
    assert db.execute(
        """SELECT time_quality, device_utc_raw, device_utc, device_uptime_ms, time_uncertainty_ms
           FROM observations"""
    ).fetchall() == [("NO_DEVICE_TIME", None, None, None, None)]
