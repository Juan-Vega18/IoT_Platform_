"""Series de observaciones, paginación por cursor, campos y agregados."""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import ANA
from .seed import SERIES_N, series_value

BASE = "/api/v1/nodes/lab-a-node-001"


def all_pages(q_client: Any, url: str, limit: int) -> list[dict]:
    items: list[dict] = []
    cursor = None
    sep = "&" if "?" in url else "?"
    for _ in range(100):
        u = f"{url}{sep}limit={limit}" + (f"&cursor={cursor}" if cursor else "")
        body = q_client.get(u, headers=ANA).json()
        items += body["items"]
        cursor = body["next_cursor"]
        if not cursor:
            return items
    raise AssertionError("paginación sin fin")


@pytest.mark.parametrize("order", ["asc", "desc"])
@pytest.mark.parametrize("basis", ["server", "device", "sequence"])
def test_cursor_pagination_returns_each_observation_once(
    q_client: Any, basis: str, order: str
) -> None:
    full = q_client.get(
        f"{BASE}/observations?time_basis={basis}&order={order}&limit=1000", headers=ANA
    ).json()["items"]
    paged = all_pages(q_client, f"{BASE}/observations?time_basis={basis}&order={order}", 2)
    assert [o["observation_id"] for o in paged] == [o["observation_id"] for o in full]
    expected = 8 if basis == "device" else 9  # device excluye NO_DEVICE_TIME
    assert len(full) == expected
    if basis == "sequence":
        keys = [(o["boot_counter"], o["sample_sequence"]) for o in full]
        assert keys == sorted(keys, reverse=order == "desc")


def test_time_fields_are_separate_and_raw_is_preserved(q_client: Any) -> None:
    items = q_client.get(f"{BASE}/observations?time_basis=sequence&order=asc", headers=ANA).json()[
        "items"
    ]
    first = items[0]
    assert first["time_source"] == "NTP" and first["time_quality"] == "SYNCED"
    assert first["device_utc_raw"] == "2026-12-01T11:59:59.750000Z"
    assert first["server_received_at"] == "2026-12-01T12:00:00.000000Z"
    assert first["server_minus_device_ms"] == pytest.approx(250.0)
    assert first["persisted_at"] != first["server_received_at"]
    no_clock = next(o for o in items if (o["boot_counter"], o["sample_sequence"]) == (1, 5))
    assert no_clock["time_quality"] == "NO_DEVICE_TIME"
    assert no_clock["device_utc"] is None and no_clock["server_minus_device_ms"] is None
    by_key = {(o["boot_counter"], o["sample_sequence"]): o for o in items}
    assert by_key[(1, 1)]["receptions"] == 2  # canónica + DUPLICATED
    assert by_key[(1, 2)]["receptions"] == 2  # canónica + IDENTITY_CONFLICT
    assert by_key[(1, 3)]["classification"] == "OUT_OF_ORDER"


def test_filters(q_client: Any) -> None:
    r = q_client.get(
        f"{BASE}/observations?time_basis=sequence&boot_counter=1&from_sequence=2&to_sequence=4",
        headers=ANA,
    ).json()["items"]
    assert sorted(o["sample_sequence"] for o in r) == [2, 3, 4]
    r = q_client.get(f"{BASE}/observations?time_quality=NO_DEVICE_TIME", headers=ANA).json()[
        "items"
    ]
    assert [(o["boot_counter"], o["sample_sequence"]) for o in r] == [(1, 5)]
    r = q_client.get(f"{BASE}/observations?delivery_type=BACKLOG", headers=ANA).json()["items"]
    assert [o["sample_sequence"] for o in r] == [3]
    r = q_client.get(
        f"{BASE}/observations?from=2026-12-01T12:00:10Z&to=2026-12-01T12:00:30Z", headers=ANA
    ).json()["items"]
    assert [o["server_received_at"] for o in r] == [
        "2026-12-01T12:00:20.000000Z",
        "2026-12-01T12:00:10.000000Z",
    ]  # [from, to)
    r = q_client.get(f"{BASE}/observations?include_data=false", headers=ANA).json()["items"]
    assert all(o["data"] is None for o in r)


@pytest.mark.parametrize(
    "query",
    [
        "from=2026-12-01T12:00:00",  # sin zona
        "from=2026-12-02T00:00:00Z&to=2026-12-01T00:00:00Z",  # rango invertido
        "time_basis=sequence&from=2026-12-01T00:00:00Z",
        "from_sequence=3",  # sin boot_counter
        "limit=0",
        "limit=1001",
    ],
)
def test_invalid_params_are_422(q_client: Any, query: str) -> None:
    assert q_client.get(f"{BASE}/observations?{query}", headers=ANA).status_code == 422


def test_cursor_is_bound_to_its_query(q_client: Any) -> None:
    body = q_client.get(f"{BASE}/observations?limit=2", headers=ANA).json()
    cursor = body["next_cursor"]
    r = q_client.get(f"{BASE}/observations?limit=2&time_basis=device&cursor={cursor}", headers=ANA)
    assert r.status_code == 400
    assert q_client.get(f"{BASE}/observations?cursor=basura", headers=ANA).status_code == 400


def test_observation_detail_lists_all_receptions(q_client: Any, ids: dict) -> None:
    obs_id, raw_id = ids[(1, 1)]
    body = q_client.get(f"/api/v1/observations/{obs_id}", headers=ANA).json()
    assert [r["raw_message_id"] for r in body["reception_list"]] == [raw_id, ids["dup"]]
    assert [r["classification"] for r in body["reception_list"]] == ["NEW", "DUPLICATED"]
    assert q_client.get("/api/v1/observations/999999", headers=ANA).status_code == 404


def test_fields_from_schema(q_client: Any) -> None:
    fields = {f["path"]: f for f in q_client.get(f"{BASE}/fields", headers=ANA).json()}
    assert fields["temperature_c"]["unit"] == "°C"
    assert fields["relative_humidity_pct"]["unit"] == "%"
    assert "sensor_status" not in fields


def test_series_without_reduction(q_client: Any) -> None:
    s = q_client.get(f"{BASE}/series?field=temperature_c", headers=ANA).json()
    assert s["downsampled"] is False and s["total_points"] == 9
    assert [p[1] for p in s["points"]] == [20.0 + i for i in range(9)]
    assert [b["boot_counter"] for b in s["boots"]] == [1, 2]
    # Huecos actuales con los tiempos de las observaciones que los rodean.
    t0 = 1796126400000  # 2026-12-01T12:00:00Z
    assert s["gaps"] == [
        {
            "boot_counter": 1,
            "from_seq": 6,
            "to_seq": 6,
            "missing_count": 1,
            "from_t_ms": t0 + 40_000,
            "to_t_ms": t0 + 60_000,
        },
        {
            "boot_counter": 2,
            "from_seq": 0,
            "to_seq": 1,
            "missing_count": 2,
            "from_t_ms": None,
            "to_t_ms": t0 + 70_000,
        },
    ]
    assert s["gaps_truncated"] is False
    # Eje del dispositivo: excluye la observación sin reloj.
    d = q_client.get(f"{BASE}/series?field=temperature_c&time_basis=device", headers=ANA).json()
    assert d["total_points"] == 8


def test_series_minmax_reduction_keeps_real_extremes(q_client: Any) -> None:
    s = q_client.get(
        "/api/v1/nodes/lab-a-node-002/series?field=temperature_c&max_points=100", headers=ANA
    ).json()
    assert s["downsampled"] is True and s["reduction"] == "minmax"
    assert s["total_points"] == SERIES_N
    assert len(s["points"]) <= 100
    values = {p[3]: p[1] for p in s["points"]}  # sample_sequence → valor
    assert values[123] == -50.0 and values[456] == 150.0
    # Cada punto es una observación real con su valor original (nunca interpolado).
    assert all(v == series_value(seq) for seq, v in values.items())
    t = [p[0] for p in s["points"]]
    assert t == sorted(t)


def test_series_unknown_or_non_numeric_field_gives_nulls(q_client: Any) -> None:
    s = q_client.get(f"{BASE}/series?field=no_existe", headers=ANA).json()
    assert s["total_points"] == 9 and all(p[1] is None for p in s["points"])
    assert q_client.get(f"{BASE}/series?field=a..b", headers=ANA).status_code == 422
    assert (
        q_client.get(f"{BASE}/series?field=x&time_basis=sequence", headers=ANA).status_code == 422
    )


def test_aggregates_by_window(q_client: Any) -> None:
    body = q_client.get(
        f"{BASE}/aggregates?field=temperature_c&window_seconds=60"
        "&from=2026-12-01T12:00:00Z&to=2026-12-01T12:02:00Z",
        headers=ANA,
    ).json()
    b0, b1 = body["buckets"]
    assert b0["bucket_start"] == "2026-12-01T12:00:00.000000Z"
    assert b0["bucket_end"] == "2026-12-01T12:01:00.000000Z"
    assert (b0["n_observations"], b0["min"], b0["max"]) == (6, 20.0, 25.0)
    assert b0["mean"] == pytest.approx(22.5)
    assert b0["stddev"] == pytest.approx(1.8708286933869707)
    assert b0["time_quality"] == {"SYNCED": 5, "UNSYNCED": 0, "NO_DEVICE_TIME": 1}
    assert (b1["n_observations"], b1["min"], b1["max"]) == (3, 26.0, 28.0)


def test_aggregates_limits(q_client: Any) -> None:
    r = q_client.get(
        f"{BASE}/aggregates?field=temperature_c&window_seconds=0.001"
        "&from=2026-01-01T00:00:00Z&to=2026-12-01T00:00:00Z",
        headers=ANA,
    )
    assert r.status_code == 422
