"""Informe de integridad y huecos."""

from __future__ import annotations

from typing import Any

from .conftest import ANA

BASE = "/api/v1/nodes/lab-a-node-001"


def test_integrity_report(q_client: Any) -> None:
    rep = q_client.get(f"{BASE}/integrity", headers=ANA).json()
    assert rep["status"] == "CRITICAL"  # hay un IDENTITY_CONFLICT
    b1, b2 = rep["boots"]
    assert (b1["boot_counter"], b1["first_sequence"], b1["last_sequence"]) == (1, 0, 7)
    assert b1["observed"] == 7 and b1["missing_count"] == 1
    assert b1["gaps"] == [
        {"first_missing": 6, "last_missing": 6, "missing_count": 1, "detected_at": None}
    ]
    # El hueco del 3 se detectó y luego se rellenó con OUT_OF_ORDER.
    assert [(g["first_missing"], g["last_missing"]) for g in b1["filled_gaps"]] == [(3, 3)]
    assert b1["filled_gaps"][0]["detected_at"] is not None
    assert (b1["duplicates"], b1["conflicts"], b1["out_of_order"]) == (1, 1, 1)
    assert b1["gap_receptions"] == 2
    assert b1["time_quality"]["NO_DEVICE_TIME"] == 1
    assert b1["delivery"] == {"LIVE": 6, "BACKLOG": 1}
    assert b1["firmware"] == "ref-1.0.0" and b1["reset_reason"] == "POWERON"
    # Arranque que empieza en seq 2: faltan 0 y 1.
    assert (b2["first_sequence"], b2["missing_count"]) == (2, 2)
    assert b2["gaps"][0]["first_missing"] == 0 and b2["gaps"][0]["last_missing"] == 1
    t = rep["totals"]
    assert (t["observed"], t["missing"], t["boots"], t["rejected"]) == (9, 3, 2, 1)
    assert rep["rejected_by_code"] == {"INVALID_JSON": 1}
    assert rep["critical_events"] == {"IDENTITY_CONFLICT": 1}
    assert rep["receiver_outages"] == [
        {
            "from": "2026-12-01T12:00:31.000000Z",
            "to": "2026-12-01T12:00:55.000000Z",
            "receiver_id": "worker-1",
            "reason": "keepalive",
        }
    ]
    assert rep["limitations"]


def test_integrity_filters(q_client: Any) -> None:
    rep = q_client.get(f"{BASE}/integrity?boot_counter=2", headers=ANA).json()
    assert [b["boot_counter"] for b in rep["boots"]] == [2]
    assert rep["status"] == "DEGRADED"
    rep = q_client.get(f"{BASE}/integrity?from=2026-12-01T12:01:05Z", headers=ANA).json()
    assert [b["boot_counter"] for b in rep["boots"]] == [2]
    rep = q_client.get(f"{BASE}/integrity?max_gaps_per_boot=0", headers=ANA).json()
    assert rep["boots"][0]["gaps"] == [] and rep["boots"][0]["missing_count"] == 1


def test_clean_node_is_ok(q_client: Any) -> None:
    rep = q_client.get("/api/v1/nodes/lab-a-node-002/integrity", headers=ANA).json()
    assert rep["status"] == "OK" and rep["totals"]["missing"] == 0


def test_gaps_paginated(q_client: Any) -> None:
    first = q_client.get(f"{BASE}/gaps?limit=1", headers=ANA).json()
    assert [(g["boot_counter"], g["first_missing"]) for g in first["items"]] == [(1, 6)]
    second = q_client.get(f"{BASE}/gaps?limit=1&cursor={first['next_cursor']}", headers=ANA).json()
    assert [
        (g["boot_counter"], g["first_missing"], g["missing_count"]) for g in second["items"]
    ] == [(2, 0, 2)]
    assert second["next_cursor"] is None
