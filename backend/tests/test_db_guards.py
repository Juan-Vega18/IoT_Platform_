"""La BD defiende la identidad y la evidencia aunque la API tuviera un bug.

Todo se ejecuta con el rol de la API (iot_api), como en producción.
"""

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
    assert r.status_code == 201
    return n


@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE nodes SET node_id = 'otro-id-123' WHERE node_id = %(n)s",
        "UPDATE nodes SET tenant_id = 'otro-tenant' WHERE node_id = %(n)s",
        "UPDATE nodes SET initial_boot_counter = 99 WHERE node_id = %(n)s",
        "UPDATE nodes SET device_type_id = 'otro-tipo' WHERE node_id = %(n)s",
        "DELETE FROM nodes WHERE node_id = %(n)s",
        "UPDATE node_mqtt_credentials SET password_hash = 'x' WHERE node_id = %(n)s",
        "DELETE FROM node_mqtt_credentials WHERE node_id = %(n)s",
        "DELETE FROM audit_events WHERE node_id = %(n)s",
        "UPDATE audit_events SET severity = 'INFO' WHERE node_id = %(n)s",
    ],
)
def test_identidad_y_auditoria_no_se_alteran(
    node: str, sql_api: psycopg.Connection[Any], stmt: str
) -> None:
    with pytest.raises(psycopg.Error):
        sql_api.execute(stmt, {"n": node})


def test_baja_no_se_revierte(node: str, sql_api: psycopg.Connection[Any]) -> None:
    sql_api.execute("UPDATE nodes SET status = 'retired' WHERE node_id = %s", (node,))
    row = sql_api.execute("SELECT retired_at FROM nodes WHERE node_id = %s", (node,)).fetchone()
    assert row[0] is not None
    with pytest.raises(psycopg.Error):
        sql_api.execute("UPDATE nodes SET status = 'active' WHERE node_id = %s", (node,))


@pytest.mark.parametrize(
    "stmt",
    [
        "INSERT INTO observations (node_id) VALUES ('x')",
        "UPDATE observations SET data = '{}'",
        "DELETE FROM raw_messages",
        "UPDATE node_state SET last_sample_sequence = 0",
        "TRUNCATE nodes",
        "TRUNCATE tenants CASCADE",
    ],
)
def test_api_no_escribe_evidencia(sql_api: psycopg.Connection[Any], stmt: str) -> None:
    with pytest.raises(psycopg.Error):
        sql_api.execute(stmt)


def test_una_sola_credencial_activa_por_nodo(node: str, sql_admin: psycopg.Connection[Any]) -> None:
    with pytest.raises(psycopg.errors.UniqueViolation):
        sql_admin.execute(
            "INSERT INTO node_mqtt_credentials (node_id, mqtt_username, mqtt_client_id, "
            "password_hash, publish_topics, subscribe_topics, issued_by) "
            "SELECT node_id, node_id, node_id, 'h', '{}', '{}', issued_by "
            "FROM node_mqtt_credentials WHERE node_id = %s",
            (node,),
        )
