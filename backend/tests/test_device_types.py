"""Tipos de dispositivo: esquema validado, versión inmutable y huella JCS."""

from __future__ import annotations

import hashlib
from typing import Any

import httpx
import psycopg
import pytest
import rfc8785

from tests.conftest import GENERIC_SCHEMA, unique


async def test_publicar_versiones_consecutivas(
    world: dict[str, Any], client: httpx.AsyncClient
) -> None:
    admin, dt = world["admin"], world["device_type_id"]
    v2 = {**GENERIC_SCHEMA, "required": []}
    skip = {"device_type_id": dt, "version": 3, "data_schema": v2}
    assert (await client.post("/device-types", headers=admin.h, json=skip)).status_code == 409
    same = {"device_type_id": dt, "version": 2, "data_schema": GENERIC_SCHEMA}
    r = await client.post("/device-types", headers=admin.h, json=same)
    assert r.status_code == 409 and "idéntico" in r.json()["detail"]
    r = await client.post(
        "/device-types",
        headers=admin.h,
        json={
            "device_type_id": dt,
            "version": 2,
            "data_schema": v2,
            "description": "sin campos obligatorios",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["schema_sha256"] == hashlib.sha256(rfc8785.dumps(v2)).hexdigest()
    listed = (
        await client.get("/device-types", headers=world["viewer"].h, params={"device_type_id": dt})
    ).json()
    assert [d["version"] for d in listed] == [1, 2]
    one = await client.get(f"/device-types/{dt}/versions/1", headers=world["viewer"].h)
    assert one.json()["data_schema"] == GENERIC_SCHEMA


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array"},
        {"type": "object", "properties": {"x": {"type": "nope"}}},
        {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"},
    ],
)
async def test_esquema_no_valido_422(
    make_user: Any, client: httpx.AsyncClient, schema: dict[str, Any]
) -> None:
    admin = await make_user(admin=True)
    r = await client.post(
        "/device-types",
        headers=admin.h,
        json={"device_type_id": unique("bad"), "version": 1, "data_schema": schema},
    )
    assert r.status_code == 422 and r.json()["errors"]


async def test_solo_admin_publica(world: dict[str, Any], client: httpx.AsyncClient) -> None:
    r = await client.post(
        "/device-types",
        headers=world["owner"].h,
        json={"device_type_id": unique("x"), "version": 1, "data_schema": GENERIC_SCHEMA},
    )
    assert r.status_code == 403


async def test_version_publicada_inmutable_en_bd(
    world: dict[str, Any], sql_api: psycopg.Connection[Any]
) -> None:
    with pytest.raises(psycopg.Error):
        sql_api.execute(
            "UPDATE device_types SET description = 'x' WHERE device_type_id = %s",
            (world["device_type_id"],),
        )
