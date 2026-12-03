"""Análisis libre (app.analysis): explorador, exportación, Y frente a X, marcas y en vivo.

Usa la BD sembrada de ``conftest.py`` (escenario conocido de ``seed.seed_standard``) y
la API con el rol ``iot_api``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.analysis.live import OVERLAP_S, _Window
from app.analysis.router import router as analysis_router

from .conftest import ANA, BETO, make_app
from .seed import SERIES_N, T0, series_value

N1 = "lab-a-node-001"
N2 = "lab-a-node-002"


@pytest.fixture(scope="module")
def client(q_database: tuple[str, dict[str, Any]], q_users: dict[str, Any]) -> Iterator[TestClient]:
    url, _ = q_database
    app = make_app(url, q_users)
    app.include_router(analysis_router, prefix="/api/v1")
    engine = create_async_engine(
        "postgresql+psycopg://" + url.split("://", 1)[1], poolclass=NullPool
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _as_api(dbapi_conn: Any, _: Any) -> None:
        with dbapi_conn.cursor() as cur:
            cur.execute("SET ROLE iot_api")
        dbapi_conn.commit()

    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    with TestClient(app) as c:
        yield c


def q(client: TestClient, body: dict[str, Any], who: dict[str, str] = ANA, **params: Any) -> Any:
    return client.post("/api/v1/query/observations", json=body, headers=who, params=params)


# --------------------------------------------------------------------------- explorador


def test_explorador_varios_nodos_y_campos(client: TestClient) -> None:
    r = q(
        client,
        {"node_ids": [N1, N2], "fields": ["temperature_c"], "order": "asc"},
        limit=1000,
        with_total=True,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 9 + SERIES_N
    assert {i["node_id"] for i in body["items"]} == {N1, N2}
    one = next(i for i in body["items"] if i["node_id"] == N1 and i["sample_sequence"] == 1)
    assert one["receptions"] == 2 and one["conflicts"] == 0
    two = next(i for i in body["items"] if i["node_id"] == N1 and i["sample_sequence"] == 2)
    assert two["conflicts"] == 1
    assert len(body["query_sha256"]) == 64
    # mismo significado, mismo SHA-256 (orden de nodos irrelevante)
    r2 = q(client, {"node_ids": [N2, N1], "fields": ["temperature_c"], "order": "asc"})
    assert r2.json()["query_sha256"] == body["query_sha256"]


def test_explorador_filtros_de_integridad(client: TestClient) -> None:
    items = q(client, {"node_ids": [N1], "classifications": ["GAP"]}).json()["items"]
    assert sorted((i["boot_counter"], i["sample_sequence"]) for i in items) == [
        (1, 4),
        (1, 7),
        (2, 2),
    ]
    dup = q(client, {"node_ids": [N1], "with_duplicates": True}).json()["items"]
    assert [i["sample_sequence"] for i in dup] == [1]
    conf = q(client, {"node_ids": [N1], "with_conflicts": True}).json()["items"]
    assert [i["sample_sequence"] for i in conf] == [2]
    boot2 = q(client, {"node_ids": [N1], "boot_counter": 2}).json()["items"]
    assert {i["sample_sequence"] for i in boot2} == {2, 3}
    nodev = q(client, {"node_ids": [N1], "time_quality": ["NO_DEVICE_TIME"]}).json()["items"]
    assert [i["sample_sequence"] for i in nodev] == [5]


def test_explorador_condiciones_por_valor(client: TestClient) -> None:
    body = {
        "node_ids": [N2],
        "fields": ["temperature_c"],
        "conditions": [{"field": "temperature_c", "op": "gte", "value": 100}],
    }
    items = q(client, body).json()["items"]
    assert [(i["sample_sequence"], i["values"]["temperature_c"]) for i in items] == [(456, 150.0)]
    body["conditions"] = [{"field": "temperature_c", "op": "between", "value": 49, "value2": 48}]
    items = q(client, body, limit=1000).json()["items"]
    assert items and all(i["values"]["temperature_c"] in (48.0, 49.0) for i in items)
    expected = sum(1 for s in range(SERIES_N) if series_value(s) in (48.0, 49.0))
    assert len(items) == expected
    body["conditions"] = [{"field": "no_existe", "op": "is_null"}]
    assert len(q(client, body, limit=1000).json()["items"]) == SERIES_N
    body["conditions"] = [{"field": "temperature_c", "op": "gt"}]
    assert q(client, body).status_code == 422


def test_explorador_cursor_recorre_todo_una_vez(client: TestClient) -> None:
    body = {"node_ids": [N2], "time_basis": "device", "order": "desc"}
    seen: list[int] = []
    cursor = None
    for _ in range(20):
        params: dict[str, Any] = {"limit": 70}
        if cursor:
            params["cursor"] = cursor
        page = q(client, body, **params).json()
        seen += [i["observation_id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == SERIES_N == len(set(seen))
    other = q(client, {**body, "order": "asc"}, cursor=page.get("next_cursor") or "x")
    assert other.status_code == 400


def test_explorador_respeta_el_tenant(client: TestClient) -> None:
    assert q(client, {"node_ids": [N1, "lab-b-node-001"]}).status_code == 404
    assert q(client, {"node_ids": [N1]}, who=BETO).status_code == 404
    assert q(client, {"node_ids": ["lab-b-node-001"]}, who=BETO).status_code == 200


def test_exportacion_con_procedencia(client: TestClient) -> None:
    body = {"node_ids": [N1], "fields": ["temperature_c"], "order": "asc"}
    r = client.post("/api/v1/query/export", json=body, headers=ANA, params={"format": "csv"})
    assert r.status_code == 200, r.text
    assert hashlib.sha256(r.content).hexdigest() == r.headers["X-Export-Sha256"]
    assert r.headers["X-Export-Rows"] == "9"
    lines = r.text.splitlines()
    meta = [x for x in lines if x.startswith("#")]
    assert any(x.startswith("# query_sha256: ") for x in meta) and lines[-1] == "# fin: filas=9"
    rows = list(csv.DictReader(io.StringIO("\n".join(x for x in lines if not x.startswith("#")))))
    assert len(rows) == 9 and rows[0]["data.temperature_c"] == "20.0"
    page = q(client, body).json()
    assert r.headers["X-Export-Query-Sha256"] == page["query_sha256"]
    nd = client.post("/api/v1/query/export", json=body, headers=ANA, params={"format": "ndjson"})
    recs = [json.loads(x) for x in nd.text.splitlines()]
    assert recs[0]["record_type"] == "export_metadata" and len(recs) == 10
    big = client.post("/api/v1/query/export", json=body, headers=ANA, params={"max_rows": 3})
    assert big.status_code == 413


# --------------------------------------------------------------------------- Y frente a X


def test_xy_empareja_valores_de_la_misma_observacion(client: TestClient) -> None:
    r = client.get(
        f"/api/v1/nodes/{N1}/xy",
        params={"x": "temperature_c", "y": "relative_humidity_pct"},
        headers=ANA,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_pairs"] == 9 and not body["reduced"]
    for x, y, _boot, _seq, _oid, _t, n in body["points"]:
        assert y - x == 20 and n == 1  # temperature_c = 20+i, humedad = 40+i
    assert body["y"]["unit"] == "%"


def test_xy_reduce_por_rejilla_sin_inventar_puntos(client: TestClient) -> None:
    r = client.get(
        f"/api/v1/nodes/{N2}/xy",
        params={"x": "temperature_c", "y": "temperature_c", "max_points": 100},
        headers=ANA,
    )
    body = r.json()
    assert body["reduced"] and body["reduction"] == "grid" and body["grid"] == 10
    assert body["total_pairs"] == SERIES_N
    assert sum(p[6] for p in body["points"]) == SERIES_N
    for x, y, _b, seq, *_ in body["points"]:
        assert x == y == series_value(seq)  # cada punto es una observación real
    values = {p[0] for p in body["points"]}
    assert -50.0 in values and 150.0 in values  # los extremos no se pierden


# --------------------------------------------------------------------------- marcas


def test_marcas_de_duplicados_conflictos_y_fuera_de_orden(client: TestClient) -> None:
    r = client.get(f"/api/v1/nodes/{N1}/marks", headers=ANA)
    assert r.status_code == 200, r.text
    got = {(m["boot_counter"], m["sample_sequence"], m["kind"]) for m in r.json()["items"]}
    assert got == {(1, 1, "DUPLICATED"), (1, 2, "IDENTITY_CONFLICT"), (1, 3, "OUT_OF_ORDER")}
    assert client.get(f"/api/v1/nodes/{N1}/marks", headers=BETO).status_code == 404


# --------------------------------------------------------------------------- en vivo


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in text.split("\n\n"):
        lines = [x for x in block.splitlines() if not x.startswith(":")]
        if not lines:
            continue
        ev = next(x[7:] for x in lines if x.startswith("event: "))
        data = json.loads(next(x[6:] for x in lines if x.startswith("data: ")))
        out.append((ev, data))
    return out


def test_en_vivo_emite_lo_guardado_con_su_identidad(client: TestClient) -> None:
    since = (T0 - timedelta(seconds=1)).isoformat()
    with client.stream(
        "GET",
        f"/api/v1/nodes/{N1}/live",
        params={"fields": ["temperature_c"], "since": since, "max_seconds": 1},
        headers=ANA,
    ) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        text = "".join(r.iter_text())
    evs = _events(text)
    assert evs[0][0] == "hello" and evs[-1][0] == "end"
    obs = [d for e, d in evs if e == "observation"]
    assert len(obs) == 9 == len({d["observation_id"] for d in obs})
    t = [d["t_server_ms"] for d in obs]
    assert t == sorted(t)
    gap = next(d for d in obs if (d["boot_counter"], d["sample_sequence"]) == (1, 4))
    assert gap["classification"] == "GAP" and gap["prev_sequence"] == 2
    assert gap["values"] == {"temperature_c": 23.0}
    recs = {(d["classification"], d["validation_status"]) for e, d in evs if e == "reception"}
    assert recs == {
        ("DUPLICATED", "ACCEPTED"),
        ("IDENTITY_CONFLICT", "ACCEPTED"),
        (None, "REJECTED"),
    }


def test_en_vivo_valida_acceso_y_campos(client: TestClient) -> None:
    assert client.get(f"/api/v1/nodes/{N1}/live", headers=BETO).status_code == 404
    r = client.get(
        f"/api/v1/nodes/{N1}/live", params={"fields": ["a b"], "max_seconds": 1}, headers=ANA
    )
    assert r.status_code == 422


def test_ventana_de_solape_no_pierde_ni_repite() -> None:
    w = _Window(T0)
    w.add(1, T0 + timedelta(seconds=30))
    assert w.low == T0 + timedelta(seconds=30 - OVERLAP_S)
    w.add(2, T0 + timedelta(seconds=25))  # confirmada tarde, dentro del margen
    assert set(w.ids()) == {1, 2}
    w.add(3, T0 + timedelta(seconds=60))
    assert set(w.ids()) == {3}  # lo anterior al margen ya no hace falta recordarlo
