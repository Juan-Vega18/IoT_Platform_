"""ADR-008: un lote guarda exactamente lo mismo que los mensajes uno a uno."""

from dataclasses import replace

import psycopg
import pytest

pytestmark = pytest.mark.integration


def _snapshot(db):
    raw = db.execute(
        """SELECT topic, payload, validation_status, rejection_code, node_id, boot_counter,
                  sample_sequence, classification, observation_id IS NOT NULL
           FROM raw_messages ORDER BY raw_message_id"""
    ).fetchall()
    observations = db.execute(
        """SELECT node_id, boot_counter, sample_sequence, delivery_type, observation_sha256
           FROM observations ORDER BY observation_id"""
    ).fetchall()
    events = db.execute(
        "SELECT event_type, severity, details, node_id FROM audit_events ORDER BY audit_event_id"
    ).fetchall()
    state = db.execute(
        "SELECT node_id, last_boot_counter, last_sample_sequence FROM node_state"
    ).fetchall()
    gaps = db.execute(
        "SELECT node_id, boot_counter, first_missing, last_missing FROM missing_sequences"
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


def test_lote_igual_que_uno_a_uno(repo, db, message):
    msgs = _mixed(message)
    for msg in msgs:
        repo.handle(msg)
    sequential = _snapshot(db)
    _clean(db)

    repo.handle_batch(msgs)

    assert _snapshot(db) == sequential
    assert [row[7] for row in sequential[0]] == [
        "NEW", "NEW", "DUPLICATED", "GAP", "OUT_OF_ORDER", "IDENTITY_CONFLICT", "NEW",
        "IDENTITY_CONFLICT", "NEW", None,
    ]


def test_lote_es_atomico(repo, db, message, monkeypatch):
    msgs = [message(0), message(1), message(2)]
    calls = 0
    original = repo._write

    def failing(cur, item):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise psycopg.OperationalError("fallo simulado")
        original(cur, item)

    monkeypatch.setattr(repo, "_write", failing)
    with pytest.raises(psycopg.OperationalError):
        repo.handle_batch(msgs)
    assert db.execute("SELECT count(*) FROM raw_messages").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (0,)
