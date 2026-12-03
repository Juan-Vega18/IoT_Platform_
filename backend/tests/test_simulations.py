"""Nodos simulados desde la interfaz: la API guarda la configuración y la audita."""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
import pytest

from tests.conftest import unique

pytestmark = pytest.mark.integration


def config(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "rate_hz": 1,
        "time_source": "NTP",
        "fields": [{"name": "temperature_c", "base": 21, "amplitude": 2, "noise_sd": 0.1}],
    }
    base.update(over)
    return base


async def create(client: httpx.AsyncClient, world: dict[str, Any], **over: Any) -> httpx.Response:
    body = {
        "node_id": unique("sim"),
        "alias": "Simulado",
        "device_type_id": world["device_type_id"],
        "device_type_version": 1,
        "config": config(),
        **over,
    }
    return await client.post(
        f"/tenants/{world['tenant_id']}/simulations", headers=world["operator"].h, json=body
    )


async def test_crear_simulacion_registra_nodo_ficha_y_auditoria(
    client: httpx.AsyncClient, world: dict[str, Any], sql_admin: psycopg.Connection[Any]
) -> None:
    r = await create(client, world)
    assert r.status_code == 201, r.text
    sim = r.json()
    node_id = sim["node_id"]
    assert sim["desired_state"] == "running" and sim["config_revision"] == 1
    assert sim["report"]["state"] is None
    r = await client.get(f"/nodes/{node_id}/profile", headers=world["viewer"].h)
    assert r.json()["profile"]["hardware"]["platform"] == "simulated"
    assert r.json()["profile"]["sampling"] == {"period_ms": 1000, "clock_source": "NTP"}
    # Un nodo simulado no recibe credencial MQTT (publica el servicio simulator/).
    r = await client.get(f"/nodes/{node_id}", headers=world["viewer"].h)
    assert r.json()["mqtt_credential"] is None
    events = {
        e[0]
        for e in sql_admin.execute(
            "SELECT event_type FROM audit_events WHERE node_id = %s", (node_id,)
        ).fetchall()
    }
    assert {"NODE_REGISTERED", "NODE_PROFILE_VERSIONED", "SIMULATION_CREATED"} <= events
    r = await client.get(f"/tenants/{world['tenant_id']}/simulations", headers=world["viewer"].h)
    assert node_id in {s["node_id"] for s in r.json()}


async def test_configuracion_que_el_worker_rechazaria_no_se_acepta(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    r = await create(client, world, config=config(fields=[{"name": "presion", "base": 1}]))
    assert r.status_code == 422
    assert "rechazaría" in r.json()["detail"]
    r = await create(client, world, config=config(rate_hz=50))
    assert r.status_code == 422
    r = await client.post(
        f"/tenants/{world['tenant_id']}/simulations",
        headers=world["viewer"].h,
        json={
            "node_id": unique("sim"),
            "device_type_id": world["device_type_id"],
            "device_type_version": 1,
            "config": config(),
        },
    )
    assert r.status_code == 403


async def test_detener_cambiar_y_revision(
    client: httpx.AsyncClient, world: dict[str, Any], sql_api: psycopg.Connection[Any]
) -> None:
    node_id = (await create(client, world)).json()["node_id"]
    url = f"/simulations/{node_id}"
    h = world["operator"].h
    r = await client.patch(
        url, headers=h, json={"expected_revision": 1, "desired_state": "stopped"}
    )
    assert r.status_code == 200 and r.json()["desired_state"] == "stopped"
    assert r.json()["config_revision"] == 1
    r = await client.patch(
        url, headers=h, json={"expected_revision": 1, "config": config(rate_hz=2, gap_rate=0.1)}
    )
    assert r.status_code == 200 and r.json()["config_revision"] == 2
    r = await client.patch(
        url, headers=h, json={"expected_revision": 1, "desired_state": "running"}
    )
    assert r.status_code == 409
    r = await client.get(f"/nodes/{node_id}/profile/versions", headers=h)
    assert r.json()[0]["profile"]["sampling"]["period_ms"] == 500
    # El servicio solo escribe reported_*; la API no puede escribirlas.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        sql_api.execute(
            "UPDATE simulated_nodes SET reported_state = 'running' WHERE node_id = %s",
            (node_id,),
        )


async def test_cupo_de_simulaciones_en_marcha(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    for _ in range(10):
        assert (await create(client, world)).status_code == 201
    r = await create(client, world)
    assert r.status_code == 409
    r = await create(client, world, start=False)
    assert r.status_code == 201
