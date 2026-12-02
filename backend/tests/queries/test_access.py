"""Filtro por tenant y solo lectura."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.queries import deps

from .conftest import ADMIN, ANA, BETO, INACTIVE

NODE_A = "/api/v1/nodes/lab-a-node-001"

ENDPOINTS = [
    "/observations",
    "/series?field=temperature_c",
    "/aggregates?field=temperature_c&window_seconds=60&from=2026-12-01T12:00:00Z&to=2026-12-01T13:00:00Z",
    "/integrity",
    "/gaps",
    "/fields",
    "/export?format=csv",
]


@pytest.mark.parametrize("suffix", ENDPOINTS)
def test_owner_tenant_can_read(q_client: Any, suffix: str) -> None:
    assert q_client.get(NODE_A + suffix, headers=ANA).status_code == 200


@pytest.mark.parametrize("suffix", ENDPOINTS)
@pytest.mark.parametrize("who", [BETO, INACTIVE])
def test_other_tenant_or_inactive_user_gets_404(q_client: Any, suffix: str, who: dict) -> None:
    # 404 y no 403: no se revela que el nodo existe en otro tenant.
    r = q_client.get(NODE_A + suffix, headers=who)
    assert r.status_code == 404, r.text


def test_unknown_node_is_404_too(q_client: Any) -> None:
    assert q_client.get("/api/v1/nodes/no-existe-001/observations", headers=ANA).status_code == 404


def test_without_user_is_401(q_client: Any) -> None:
    assert q_client.get(NODE_A + "/observations").status_code == 401


def test_platform_admin_reads_any_tenant(q_client: Any) -> None:
    assert q_client.get(NODE_A + "/observations", headers=ADMIN).status_code == 200
    assert (
        q_client.get("/api/v1/nodes/lab-b-node-001/observations", headers=ADMIN).status_code == 200
    )


def test_observation_and_raw_of_other_tenant_are_404(q_client: Any, ids: dict) -> None:
    obs_id, raw_id = ids[(1, 0)]
    assert q_client.get(f"/api/v1/observations/{obs_id}", headers=BETO).status_code == 404
    assert q_client.get(f"/api/v1/raw-messages/{raw_id}", headers=BETO).status_code == 404
    assert q_client.get(f"/api/v1/raw-messages/{raw_id}/payload", headers=BETO).status_code == 404
    # Un rechazo sin nodo registrado pertenece al tenant de su topic.
    rej = ids["rej_unknown"]
    assert q_client.get(f"/api/v1/raw-messages/{rej}", headers=ANA).status_code == 200
    assert q_client.get(f"/api/v1/raw-messages/{rej}", headers=BETO).status_code == 404


def test_lists_without_node_are_filtered_by_tenant(q_client: Any) -> None:
    raw = q_client.get("/api/v1/raw-messages?limit=1000", headers=BETO).json()["items"]
    assert raw and {r["topic"].split("/")[2] for r in raw} == {"lab-b"}
    ev = q_client.get("/api/v1/audit-events?limit=1000", headers=BETO).json()["items"]
    assert ev == []
    ev_a = q_client.get("/api/v1/audit-events?limit=1000", headers=ANA).json()["items"]
    assert ev_a and all(e["node_id"] == "lab-a-node-001" for e in ev_a)
    # Los eventos de plataforma (receptor) solo los ve un administrador.
    assert "WORKER_CONNECTED" not in {e["event_type"] for e in ev_a}
    ev_admin = q_client.get("/api/v1/audit-events?limit=1000", headers=ADMIN).json()["items"]
    assert "WORKER_CONNECTED" in {e["event_type"] for e in ev_admin}


def test_session_is_read_only(q_client: Any) -> None:
    """Aunque el rol iot_api pueda insertar en catálogo, la sesión de consultas no puede."""
    app = q_client.app
    get_db = app.dependency_overrides[deps.get_db]

    async def attempt() -> None:
        agen = get_db()
        db = await agen.__anext__()
        await deps.get_read_db(db)
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await db.execute(text("INSERT INTO tenants (tenant_id, name) VALUES ('zzz', 'z')"))
        await agen.aclose()

    asyncio.run(attempt())


def test_api_role_cannot_modify_evidence(q_database: tuple[str, dict]) -> None:
    """Defensa en profundidad: con SET ROLE iot_api no hay UPDATE sobre la evidencia."""
    import psycopg

    url, _ = q_database
    with psycopg.connect(url) as conn:
        conn.execute("SET ROLE iot_api")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE observations SET data = '{}'")
