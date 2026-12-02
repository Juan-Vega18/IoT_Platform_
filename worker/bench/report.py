"""Informe del banco: compara lo tomado por los nodos con lo guardado en PostgreSQL.

Además de contar faltantes, reconstruye la clasificación esperada de cada
mensaje (oráculo independiente de ADR-004 §4) en el orden en que el worker los
guardó y la compara con la que guardó el worker.
"""

from __future__ import annotations

import json
import math
import subprocess
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

import psycopg

from bench.infra import WORKER_DIR
from bench.simulator import Identity, SampleRecord
from worker.contract.fingerprint import observation_sha256  # type: ignore[import-untyped]


def percentiles(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "p50": None, "p95": None, "p99": None, "max": None, "mean": None}
    ordered = sorted(values)

    def pick(q: float) -> float:
        # Percentil por rango más cercano (sin interpolar).
        return round(ordered[max(0, math.ceil(q * len(ordered)) - 1)], 2)

    return {
        "n": len(ordered),
        "p50": pick(0.50),
        "p95": pick(0.95),
        "p99": pick(0.99),
        "max": round(ordered[-1], 2),
        "mean": round(sum(ordered) / len(ordered), 2),
    }


def git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=WORKER_DIR, capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() or None
    except OSError:
        return None


def _oracle(rows: Iterable[tuple[Any, ...]]) -> tuple[Counter[str], list[dict[str, Any]]]:
    """Clasificación esperada por ADR-004 §4, en orden de raw_message_id por nodo."""
    stored: dict[Identity, bytes] = {}
    max_seq: dict[tuple[str, int], int] = {}
    expected_counts: Counter[str] = Counter()
    mismatches: list[dict[str, Any]] = []
    for raw_id, node, boot, seq, classification, payload in rows:
        envelope = json.loads(bytes(payload))
        digest = observation_sha256(envelope)
        identity: Identity = (node, boot, seq)
        if identity in stored:
            expected = "DUPLICATED" if stored[identity] == digest else "IDENTITY_CONFLICT"
        else:
            nxt = max_seq.get((node, boot), -1) + 1
            expected = "NEW" if seq == nxt else ("GAP" if seq > nxt else "OUT_OF_ORDER")
            stored[identity] = digest
            max_seq[(node, boot)] = max(seq, max_seq.get((node, boot), -1))
        expected_counts[expected] += 1
        if expected != classification:
            mismatches.append({"raw_message_id": raw_id, "identity": list(identity),
                               "expected": expected, "stored": classification})
    return expected_counts, mismatches


def build_report(database_url: str, tenant: str, records: list[SampleRecord],
                 meta: dict[str, Any]) -> dict[str, Any]:
    by_identity = {rec.identity: rec for rec in records}
    nodes = sorted({rec.node_id for rec in records})
    with psycopg.connect(database_url) as conn:
        obs = conn.execute(
            """SELECT node_id, boot_counter, sample_sequence, delivery_type,
                      extract(epoch FROM server_received_at)::float8,
                      extract(epoch FROM persisted_at)::float8, time_quality
               FROM observations WHERE node_id = ANY(%s)""",
            (nodes,),
        ).fetchall()
        raw_counts: dict[str, int] = dict(conn.execute(
            """SELECT coalesce(classification, 'REJECTED:' || rejection_code), count(*)
               FROM raw_messages WHERE node_id = ANY(%s) AND topic LIKE '%%/telemetry'
               GROUP BY 1""",
            (nodes,),
        ).fetchall())
        accepted_rows = conn.execute(
            """SELECT raw_message_id, node_id, boot_counter, sample_sequence, classification,
                      payload
               FROM raw_messages
               WHERE node_id = ANY(%s) AND validation_status = 'ACCEPTED'
                 AND topic LIKE '%%/telemetry'
               ORDER BY node_id, raw_message_id""",
            (nodes,),
        ).fetchall()
        gaps_now = conn.execute(
            "SELECT coalesce(sum(missing_count), 0) FROM missing_sequences WHERE node_id = ANY(%s)",
            (nodes,),
        ).fetchone()
        events: dict[str, int] = dict(conn.execute(
            """SELECT event_type, count(*) FROM audit_events
               WHERE node_id = ANY(%s) OR node_id IS NULL GROUP BY 1""",
            (nodes,),
        ).fetchall())
        persisted_window = meta.get("persisted_window")
        persisted_in_window = None
        if persisted_window:
            row = conn.execute(
                """SELECT count(*) FROM raw_messages
                   WHERE node_id = ANY(%s)
                     AND persisted_at > to_timestamp(%s) AND persisted_at < to_timestamp(%s)""",
                (nodes, persisted_window[0], persisted_window[1]),
            ).fetchone()
            persisted_in_window = int(row[0]) if row else None

    stored = {(n, b, s): (d, rcv, per, tq) for n, b, s, d, rcv, per, tq in obs}
    expected = set(by_identity)
    missing = sorted(expected - set(stored))
    unexpected = sorted(set(stored) - expected)

    e2e_live, broker_live, processing, staleness_backlog = [], [], [], []
    for identity, (delivery, received, persisted, _tq) in stored.items():
        rec = by_identity.get(identity)
        if rec is None:
            continue
        processing.append((persisted - received) * 1000)
        if delivery == "LIVE" and rec.first_live_publish is not None:
            e2e_live.append((persisted - rec.first_live_publish) * 1000)
            broker_live.append((received - rec.first_live_publish) * 1000)
        else:
            staleness_backlog.append((persisted - rec.taken_at) * 1000)

    lost = [by_identity[m] for m in missing]
    lost_acked = [r for r in lost if r.puback_at is not None]
    missing_detail = {
        "acked_by_broker": len(lost_acked),
        "first_publish_at": min((r.publishes[0][0] for r in lost if r.publishes), default=None),
        "last_publish_at": max((r.publishes[-1][0] for r in lost if r.publishes), default=None),
        "by_last_delivery": dict(Counter(r.publishes[-1][1] for r in lost if r.publishes)),
    }

    persisted_times = sorted(v[2] for v in stored.values())
    span = persisted_times[-1] - persisted_times[0] if len(persisted_times) > 1 else 0.0
    # Ritmo de vaciado: solo lo guardado con los nodos ya parados (sin competir por CPU
    # con el simulador). Es la capacidad real de las réplicas cuando hay cola.
    stop_at = next((e["at"] for e in meta.get("timeline", [])
                    if e["event"] == "sampling_stopped"), None)
    drain_rate = None
    if stop_at is not None:
        after = [t for t in persisted_times if t > stop_at + 1]
        if len(after) > 100:
            drain_rate = round(len(after) / (after[-1] - after[0]), 2)
    expected_counts, mismatches = _oracle(accepted_rows)
    delivery_counts = Counter(v[0] for v in stored.values())
    time_quality = Counter(v[3] for v in stored.values())
    identity_conflicts = int(raw_counts.get("IDENTITY_CONFLICT", 0))
    injected_conflicts = int(meta.get("injected", {}).get("identity_conflicts", 0))
    unexpected_conflicts = identity_conflicts - injected_conflicts
    rejected = sum(v for k, v in raw_counts.items() if k.startswith("REJECTED"))

    checks = {
        "zero_missing": not missing,
        "zero_unexpected": not unexpected,
        "classification_matches_oracle": not mismatches,
        "no_unexpected_identity_conflicts": unexpected_conflicts == 0,
        "no_rejected": rejected == 0,
        "no_gaps_now": int(gaps_now[0] if gaps_now else 0) == 0,
    }
    if persisted_in_window is not None:
        checks["nothing_persisted_during_db_outage"] = persisted_in_window == 0
    for name, ok in meta.get("extra_checks", {}).items():
        checks[name] = bool(ok)

    return {
        **{k: v for k, v in meta.items() if k not in {"persisted_window", "extra_checks"}},
        "git_commit": meta.get("git_commit") or git_commit(),
        "tenant": tenant,
        "nodes": len(nodes),
        "expected_identities": len(expected),
        "stored_observations": len(stored),
        "missing_count": len(missing),
        "missing": [list(m) for m in missing[:200]],
        "missing_detail": missing_detail,
        "unexpected_count": len(unexpected),
        "raw_classifications": raw_counts,
        "oracle_classifications": dict(expected_counts),
        "classification_mismatches": mismatches[:50],
        "classification_mismatch_count": len(mismatches),
        "duplicates_raw": int(raw_counts.get("DUPLICATED", 0)),
        "identity_conflicts": identity_conflicts,
        "rejected": rejected,
        "gaps_now": int(gaps_now[0] if gaps_now else 0),
        "audit_events": events,
        "delivery_types": dict(delivery_counts),
        "time_quality": dict(time_quality),
        "persisted_during_db_outage": persisted_in_window,
        "latency_ms": {
            "live_publish_to_persisted": percentiles(e2e_live),
            "live_publish_to_server_received": percentiles(broker_live),
            "received_to_persisted": percentiles(processing),
            "backlog_taken_to_persisted": percentiles(staleness_backlog),
        },
        "throughput_msg_s": round(len(stored) / span, 2) if span > 0 else None,
        "drain_throughput_msg_s": drain_rate,
        "checks": checks,
        "verdict": "PASS" if all(checks.values()) else "FAIL",
    }
