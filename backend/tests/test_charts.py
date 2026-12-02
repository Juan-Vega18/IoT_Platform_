"""Gráficas y tableros guardados: permisos, concurrencia, auditoría y guardas de la BD."""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
import pytest

from tests.conftest import unique


@pytest.fixture
async def node(world: dict[str, Any], client: httpx.AsyncClient) -> str:
    n = unique("g")
    r = await client.post(
        f"/tenants/{world['tenant_id']}/nodes",
        headers=world["operator"].h,
        json={"node_id": n, "device_type_id": world["device_type_id"], "device_type_version": 1},
    )
    assert r.status_code == 201, r.text
    return n


def spec(node: str, **kw: Any) -> dict[str, Any]:
    return {
        "kind": "time",
        "series": [{"node_id": node, "field": "temperature_c"}],
        "range": {"mode": "relative", "last_seconds": 3600},
        **kw,
    }


async def test_crear_listar_y_ver_con_visibilidad(
    world: dict[str, Any], client: httpx.AsyncClient, node: str
) -> None:
    t = world["tenant_id"]
    viewer, owner = world["viewer"], world["owner"]
    r = await client.post(
        f"/tenants/{t}/charts",
        headers=viewer.h,
        json={"name": "Temperatura del lab", "spec": spec(node)},
    )
    assert r.status_code == 201, r.text
    chart = r.json()
    assert chart["visibility"] == "private" and chart["revision"] == 1 and chart["can_edit"]
    assert chart["spec"]["aggregation"]["mode"] == "none"
    # privada: el owner del tenant no la ve
    assert (await client.get(f"/charts/{chart['chart_id']}", headers=owner.h)).status_code == 404
    listed = (await client.get(f"/tenants/{t}/charts", headers=owner.h)).json()
    assert chart["chart_id"] not in {c["chart_id"] for c in listed}
    # compartida: la ve y, como owner, puede editarla
    r = await client.put(
        f"/charts/{chart['chart_id']}",
        headers=viewer.h,
        json={"name": "Temperatura", "visibility": "tenant", "spec": spec(node), "revision": 1},
    )
    assert r.status_code == 200 and r.json()["revision"] == 2
    seen = (await client.get(f"/charts/{chart['chart_id']}", headers=owner.h)).json()
    assert seen["can_edit"] is True
    op = (await client.get(f"/charts/{chart['chart_id']}", headers=world["operator"].h)).json()
    assert op["can_edit"] is False
    # fuera del tenant: 404
    out = await client.get(f"/charts/{chart['chart_id']}", headers=world["outsider"].h)
    assert out.status_code == 404


async def test_concurrencia_optimista_y_auditoria(
    world: dict[str, Any],
    client: httpx.AsyncClient,
    node: str,
    sql_admin: psycopg.Connection[Any],
) -> None:
    viewer = world["viewer"]
    c = (
        await client.post(
            f"/tenants/{world['tenant_id']}/charts",
            headers=viewer.h,
            json={"name": "A", "spec": spec(node)},
        )
    ).json()
    body = {"name": "B", "spec": spec(node), "revision": 1}
    assert (await client.put(f"/charts/{c['chart_id']}", headers=viewer.h, json=body)).is_success
    stale = await client.put(f"/charts/{c['chart_id']}", headers=viewer.h, json=body)
    assert stale.status_code == 409
    r = await client.post(
        f"/charts/{c['chart_id']}/archive", headers=viewer.h, json={"revision": 2}
    )
    assert r.status_code == 204
    assert (await client.get(f"/charts/{c['chart_id']}", headers=viewer.h)).status_code == 404
    events = [
        row[0]
        for row in sql_admin.execute(
            "SELECT event_type FROM audit_events WHERE details->>'chart_id' = %s "
            "ORDER BY audit_event_id",
            (c["chart_id"],),
        )
    ]
    assert events == ["CHART_CREATED", "CHART_UPDATED", "CHART_ARCHIVED"]


@pytest.mark.parametrize(
    ("patch", "detail"),
    [
        ({"kind": "xy"}, "x_field"),
        ({"aggregation": {"mode": "mean"}}, "window_seconds"),
        (
            {
                "range": {
                    "mode": "absolute",
                    "from": "2026-12-02T10:00:00",
                    "to": "2026-12-02T11:00:00Z",
                }
            },
            "zona",
        ),
        ({"series": []}, "series"),
    ],
)
async def test_especificacion_invalida(
    world: dict[str, Any], client: httpx.AsyncClient, node: str, patch: dict[str, Any], detail: str
) -> None:
    r = await client.post(
        f"/tenants/{world['tenant_id']}/charts",
        headers=world["viewer"].h,
        json={"name": "x", "spec": spec(node, **patch)},
    )
    assert r.status_code == 422
    assert detail in r.text


async def test_no_se_mezclan_nodos_de_otro_tenant(
    world: dict[str, Any], client: httpx.AsyncClient
) -> None:
    r = await client.post(
        f"/tenants/{world['tenant_id']}/charts",
        headers=world["viewer"].h,
        json={"name": "x", "spec": spec("nodo-ajeno-001")},
    )
    assert r.status_code == 422 and "nodo-ajeno-001" in r.text


async def test_tablero_muestra_solo_lo_visible(
    world: dict[str, Any], client: httpx.AsyncClient, node: str
) -> None:
    t = world["tenant_id"]
    owner, viewer = world["owner"], world["viewer"]
    shared = (
        await client.post(
            f"/tenants/{t}/charts",
            headers=owner.h,
            json={"name": "Compartida", "visibility": "tenant", "spec": spec(node)},
        )
    ).json()
    private = (
        await client.post(
            f"/tenants/{t}/charts", headers=owner.h, json={"name": "Mía", "spec": spec(node)}
        )
    ).json()
    r = await client.post(
        f"/tenants/{t}/dashboards",
        headers=owner.h,
        json={
            "name": "Sala limpia",
            "visibility": "tenant",
            "layout": [
                {"chart_id": shared["chart_id"], "width": "half"},
                {"chart_id": private["chart_id"]},
            ],
        },
    )
    assert r.status_code == 201, r.text
    d = r.json()
    assert len(d["charts"]) == 2 and d["hidden_charts"] == 0
    seen = (await client.get(f"/dashboards/{d['dashboard_id']}", headers=viewer.h)).json()
    assert [c["chart_id"] for c in seen["charts"]] == [shared["chart_id"]]
    assert seen["hidden_charts"] == 1 and seen["can_edit"] is False
    bad = await client.post(
        f"/tenants/{t}/dashboards",
        headers=owner.h,
        json={"name": "x", "layout": [{"chart_id": "00000000-0000-4000-8000-000000000000"}]},
    )
    assert bad.status_code == 422


@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE saved_charts SET tenant_id = 'otro' WHERE chart_id = %(c)s",
        "UPDATE saved_charts SET created_by = created_by + 1 WHERE chart_id = %(c)s",
        "UPDATE saved_charts SET name = 'x' WHERE chart_id = %(c)s",  # sin subir revision
        "DELETE FROM saved_charts WHERE chart_id = %(c)s",
    ],
)
async def test_guardas_de_la_bd(
    world: dict[str, Any],
    client: httpx.AsyncClient,
    node: str,
    sql_api: psycopg.Connection[Any],
    stmt: str,
) -> None:
    c = (
        await client.post(
            f"/tenants/{world['tenant_id']}/charts",
            headers=world["viewer"].h,
            json={"name": "A", "spec": spec(node)},
        )
    ).json()
    with pytest.raises(psycopg.Error):
        sql_api.execute(stmt, {"c": c["chart_id"]})
