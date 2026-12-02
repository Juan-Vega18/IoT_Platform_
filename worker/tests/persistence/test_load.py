"""Contención por nodo entre réplicas y medida secuencial informativa."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from random import Random
from threading import Barrier
from time import perf_counter

import pytest

from worker.persistence.repository import IngestRepository

pytestmark = pytest.mark.integration


def test_concurrencia(db, worker_dsn, registry, message):
    rng = Random(26)
    sequences = list(range(200))
    sequences.extend(rng.sample(sequences, 40))
    rng.shuffle(sequences)
    workers = 50
    start = Barrier(workers)

    def publish(index):
        receiver = f"worker-{index}"
        with closing(
            IngestRepository(worker_dsn, registry, receiver_id=receiver, broker_id="broker-a")
        ) as repo:
            start.wait(timeout=30)
            for seq in sequences[index::workers]:
                repo.handle(replace(message(seq), receiver_id=receiver))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(publish, range(workers)))

    rows = db.execute(
        """SELECT r.sample_sequence, r.classification, r.validation_status,
                  o.node_id, o.boot_counter, o.sample_sequence, o.first_raw_message_id,
                  r.raw_message_id
           FROM raw_messages r LEFT JOIN observations o USING (observation_id)
           ORDER BY r.raw_message_id"""
    ).fetchall()
    assert Counter(row[0] for row in rows) == Counter(sequences)
    seen = set()
    highest = -1
    for seq, classification, status, node, boot, canonical_seq, first_raw, raw_id in rows:
        assert (status, node, boot, canonical_seq) == ("ACCEPTED", "node-001", 5, seq)
        if seq in seen:
            assert classification == "DUPLICATED"
            assert first_raw < raw_id
        else:
            if seq == highest + 1:
                expected = "NEW"
            elif seq > highest + 1:
                expected = "GAP"
            else:
                expected = "OUT_OF_ORDER"
            assert classification == expected
            assert first_raw == raw_id
            highest = max(seq, highest)
            seen.add(seq)
    assert db.execute(
        """SELECT count(*), count(DISTINCT (node_id, boot_counter, sample_sequence))
           FROM observations"""
    ).fetchone() == (200, 200)
    assert db.execute("SELECT * FROM missing_sequences").fetchall() == []


def test_rendimiento_secuencial(db, repo, message, capsys):
    messages = [message(seq) for seq in range(2000)]
    start = perf_counter()
    for msg in messages:
        repo.handle(msg)
    elapsed = perf_counter() - start
    assert db.execute("SELECT count(*) FROM observations").fetchone() == (len(messages),)
    with capsys.disabled():
        print(
            f"\nIngesta secuencial: 2000 mensajes en {elapsed:.2f} s "
            f"({2000 / elapsed:.1f} mensajes/s)"
        )
