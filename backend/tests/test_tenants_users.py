"""Usuarios, tenants, pertenencias y auditoría administrativa."""

from __future__ import annotations

from typing import Any

import httpx
import psycopg

from tests.conftest import unique


async def test_solo_admin_crea_usuarios_y_tenants(
    make_user: Any, client: httpx.AsyncClient
) -> None:
    admin = await make_user(admin=True)
    user = await make_user()
    email = f"{unique('n')}@example.org"
    payload = {"email": email, "password": "clave-suficientemente-larga"}
    assert (await client.post("/users", headers=user.h, json=payload)).status_code == 403
    r = await client.post("/users", headers=admin.h, json=payload)
    assert r.status_code == 201 and r.json()["email"] == email
    assert (await client.post("/users", headers=admin.h, json=payload)).status_code == 409
    corta = {"email": f"{unique('c')}@example.org", "password": "corta"}
    assert (await client.post("/users", headers=admin.h, json=corta)).status_code == 422
    tenant = {"tenant_id": unique("t"), "name": "X"}
    assert (await client.post("/tenants", headers=user.h, json=tenant)).status_code == 403
    assert (await client.post("/tenants", headers=admin.h, json=tenant)).status_code == 201
    assert (await client.post("/tenants", headers=admin.h, json=tenant)).status_code == 409
    bad = {"tenant_id": "Con/Barra", "name": "X"}
    assert (await client.post("/tenants", headers=admin.h, json=bad)).status_code == 422


async def test_visibilidad_y_roles_del_tenant(
    world: dict[str, Any], client: httpx.AsyncClient
) -> None:
    t = world["tenant_id"]
    r = await client.get("/tenants", headers=world["viewer"].h)
    assert [x["tenant_id"] for x in r.json()] == [t] and r.json()[0]["role"] == "viewer"
    assert (await client.get(f"/tenants/{t}", headers=world["outsider"].h)).status_code == 404
    assert (await client.get(f"/tenants/{t}", headers=world["viewer"].h)).status_code == 200
    r = await client.patch(f"/tenants/{t}", headers=world["operator"].h, json={"name": "Y"})
    assert r.status_code == 403
    r = await client.patch(f"/tenants/{t}", headers=world["owner"].h, json={"name": "Nuevo"})
    assert r.status_code == 200 and r.json()["name"] == "Nuevo"
    me = (await client.get("/auth/me", headers=world["operator"].h)).json()
    assert me["memberships"] == [{"tenant_id": t, "name": "Nuevo", "role": "operator"}]


async def test_no_se_queda_sin_owner(world: dict[str, Any], client: httpx.AsyncClient) -> None:
    t, owner = world["tenant_id"], world["owner"]
    r = await client.put(
        f"/tenants/{t}/members/{owner.user_id}", headers=owner.h, json={"role": "viewer"}
    )
    assert r.status_code == 409
    r = await client.delete(f"/tenants/{t}/members/{owner.user_id}", headers=owner.h)
    assert r.status_code == 409
    r = await client.delete(f"/tenants/{t}/members/{world['viewer'].user_id}", headers=owner.h)
    assert r.status_code == 204
    assert (await client.get(f"/tenants/{t}", headers=world["viewer"].h)).status_code == 404
    members = (await client.get(f"/tenants/{t}/members", headers=owner.h)).json()
    assert {m["role"] for m in members} == {"owner", "operator"}


async def test_eventos_administrativos_del_tenant(
    world: dict[str, Any], client: httpx.AsyncClient
) -> None:
    t = world["tenant_id"]
    assert (
        await client.get(f"/tenants/{t}/admin-events", headers=world["viewer"].h)
    ).status_code == 403
    r = await client.get(
        f"/tenants/{t}/admin-events", headers=world["owner"].h, params={"limit": 2}
    )
    assert r.status_code == 200
    page = r.json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    r2 = await client.get(
        f"/tenants/{t}/admin-events",
        headers=world["owner"].h,
        params={"limit": 50, "cursor": page["next_cursor"]},
    )
    types = [e["event_type"] for e in page["items"] + r2.json()["items"]]
    assert types[-1] == "TENANT_CREATED"
    assert types.count("MEMBER_ADDED") == 2
    ids = [e["audit_event_id"] for e in page["items"] + r2.json()["items"]]
    assert ids == sorted(ids, reverse=True)


async def test_admin_no_se_desactiva_a_si_mismo(
    make_user: Any, client: httpx.AsyncClient, sql_admin: psycopg.Connection[Any]
) -> None:
    admin = await make_user(admin=True)
    r = await client.patch(f"/users/{admin.user_id}", headers=admin.h, json={"is_active": False})
    assert r.status_code == 409
    other = await make_user()
    r = await client.patch(
        f"/users/{other.user_id}", headers=admin.h, json={"is_platform_admin": True}
    )
    assert r.status_code == 200 and r.json()["is_platform_admin"] is True
    ev = sql_admin.execute(
        "SELECT details FROM audit_events WHERE event_type = 'USER_UPDATED' "
        "AND (details->>'user_id')::bigint = %s",
        (other.user_id,),
    ).fetchone()[0]
    assert ev["changes"]["is_platform_admin"] == {"before": False, "after": True}
