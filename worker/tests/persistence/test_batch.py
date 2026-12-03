"""ADR-008: un lote guarda exactamente lo mismo que los mensajes uno a uno."""

from dataclasses import replace
from itertools import product

import psycopg
import pytest

pytestmark = pytest.mark.integration


def _snapshot(db):
    raw = db.execute(
        """SELECT r.topic, r.payload, r.validation_status, r.rejection_code, r.node_id,
                  r.boot_counter, r.sample_sequence, r.classification,
                  o.node_id, o.boot_counter, o.sample_sequence,
                  o.first_raw_message_id = r.raw_message_id
           FROM raw_messages r LEFT JOIN observations o USING (observation_id)
           ORDER BY r.raw_message_id"""
    ).fetchall()
    observations = db.execute(
        """SELECT node_id, boot_counter, sample_sequence, delivery_type, observation_sha256
           FROM observations ORDER BY observation_id"""
    ).fetchall()
    events = db.execute(
        """SELECT e.event_type, e.severity, e.details, e.node_id, r.sample_sequence,
                  o.sample_sequence
           FROM audit_events e LEFT JOIN raw_messages r USING (raw_message_id)
           LEFT JOIN observations o ON o.observation_id = e.observation_id
           ORDER BY e.audit_event_id"""
    ).fetchall()
    state = db.execute(
        """SELECT s.node_id, s.last_boot_counter, s.last_sample_sequence, s.last_seen_at,
                  o.node_id, o.boot_counter, o.sample_sequence
           FROM node_state s JOIN observations o ON o.observation_id = s.last_observation_id
           ORDER BY s.node_id"""
    ).fetchall()
    gaps = db.execute(
        """SELECT node_id, boot_counter, first_missing, last_missing FROM missing_sequences
           ORDER BY node_id, boot_counter, first_missing"""
    ).fetchall()
    return raw, observations, events, state, gaps


def _clean(db):
    db.execute("SET session_replication_role = replica")
    db.execute("TRUNCATE raw_messages, observations, node_state, audit_events")
    db.execute("SET session_replication_role = DEFAULT")


def _mixed(message):
    return [
        message(0),
        message(1),
        replace(message(1), dup=True),  # DUPLICATED dentro del lote
        message(4),  # GAP 2-3
        message(2, delivery="BACKLOG"),  # OUT_OF_ORDER
        message(4, temp=99),  # IDENTITY_CONFLICT dentro del lote
        message(0, boot=6),  # reinicio
        message(0, boot=5, delivery="LIVE", temp=21),  # conflicto + BOOT_REGRESSION
        message(status=True),
        replace(message(7), payload=b"{no es json"),  # rechazo
    ]


def _write_chunks(repo, msgs, ack_chunk):
    # El consumidor MQTT llama al repositorio una vez por tramo.
    chunk = ack_chunk or len(msgs)
    for start in range(0, len(msgs), chunk):
        repo.handle_batch(msgs[start : start + chunk])


@pytest.mark.parametrize(
    "defer_writes,combine_inserts,overlap_chunk,batch_classify,pipeline,set_flush,ack_chunk",
    [
        (*legacy, False, 0)
        for legacy in product([True, False], [True, False], [0, 3], [True, False], [True, False])
    ] + [
        (True, True, 3, True, True, True, 0),
        (True, True, 3, True, True, True, 4),
        (True, False, 0, False, False, True, 0),
        (False, False, 0, False, False, True, 3),
    ],
)
def test_lote_igual_que_uno_a_uno(
    repo, db, message, monkeypatch, defer_writes, combine_inserts, overlap_chunk, batch_classify,
    pipeline, set_flush, ack_chunk,
):
    db.execute(
        """INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version)
           VALUES ('node-002', 'lab-a', 'generic-env', 1) ON CONFLICT DO NOTHING"""
    )
    msgs = _mixed(message)
    msgs[2:2] = [message(0, node="node-002"), message(2, node="node-002")]
    for msg in msgs:
        repo.handle(msg)
    sequential = _snapshot(db)
    _clean(db)

    monkeypatch.setattr(repo, "_batch_classify", batch_classify)
    monkeypatch.setattr(repo, "_pipeline", pipeline)
    monkeypatch.setattr(repo, "_defer_writes", defer_writes)
    monkeypatch.setattr(repo, "_combine_inserts", combine_inserts)
    monkeypatch.setattr(repo, "_overlap_chunk", overlap_chunk)
    monkeypatch.setattr(repo, "_set_flush", set_flush)
    _write_chunks(repo, msgs, ack_chunk)

    assert _snapshot(db) == sequential
    assert [row[7] for row in sequential[0]] == [
        "NEW", "NEW", "NEW", "GAP", "DUPLICATED", "GAP", "OUT_OF_ORDER", "IDENTITY_CONFLICT", "NEW",
        "IDENTITY_CONFLICT", "NEW", None,
    ]


def test_lote_es_atomico(repo, db, message, monkeypatch):
    msgs = [message(0), message(1), message(2)]
    calls = 0
    original = repo._write

    def failing(cur, item, *rest):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise psycopg.OperationalError("fallo simulado")
        original(cur, item, *rest)

    monkeypatch.setattr(repo, "_write", failing)
    with pytest.raises(psycopg.OperationalError):
        repo.handle_batch(msgs)
    assert db.execute("SELECT count(*) FROM raw_messages").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (0,)


@pytest.mark.parametrize(
    "batch_classify,pipeline,set_flush,ack_chunk",
    [(classify, pipe, False, 0) for classify, pipe in product([True, False], repeat=2)]
    + [(True, True, True, 0), (True, True, True, 4), (False, False, True, 0)],
)
def test_lote_con_historia_previa(
    repo, db, message, monkeypatch, batch_classify, pipeline, set_flush, ack_chunk,
):
    """El estado del lote parte de lo ya guardado (duplicados y reinicios previos)."""
    history = [message(0), message(1), message(3), message(0, boot=7)]
    batch = [
        replace(message(1), dup=True),  # DUPLICATED de algo ya guardado
        message(1, temp=50),  # IDENTITY_CONFLICT con lo guardado
        message(2, delivery="BACKLOG"),  # OUT_OF_ORDER (max previo 3)
        message(5),  # GAP 4-4, además BOOT_REGRESSION (7 > 5)
        message(1, boot=7),
        message(0, boot=8),
        message(6),  # LIVE de boot anterior: node_state sí debe retroceder
        message(0, boot=4, delivery="BACKLOG"),  # boot inferior: no cambia node_state
        message(4, delivery="BACKLOG"),  # secuencia inferior del mismo boot: tampoco
    ]
    for msg in history + batch:
        repo.handle(msg)
    sequential = _snapshot(db)
    _clean(db)
    for msg in history:
        repo.handle(msg)
    monkeypatch.setattr(repo, "_batch_classify", batch_classify)
    monkeypatch.setattr(repo, "_pipeline", pipeline)
    monkeypatch.setattr(repo, "_overlap_chunk", 2)
    monkeypatch.setattr(repo, "_set_flush", set_flush)
    _write_chunks(repo, batch, ack_chunk)
    assert _snapshot(db) == sequential


def test_lote_bloquea_todos_sus_nodos(repo, db, message, database_url, monkeypatch):
    nodes = ["node-001", "node-x", "node-y"]
    msgs = [message(0)] + [
        replace(message(0), topic=f"iot/v1/lab-a/{node}/telemetry") for node in nodes[1:]
    ]
    held: list[bool] = []
    original = repo._write_all

    def check(cur, items, *rest):
        with psycopg.connect(database_url, autocommit=True) as other:
            for node in nodes:
                row = other.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (node,)
                ).fetchone()
                held.append(not row[0])
        original(cur, items, *rest)

    monkeypatch.setattr(repo, "_write_all", check)
    repo.handle_batch(msgs)
    assert held == [True, True, True]
