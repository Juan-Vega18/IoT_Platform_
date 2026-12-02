"""Login, JWT de acceso y refresh rotatorio con detección de reutilización."""

from __future__ import annotations

import time
from typing import Any

import httpx
import jwt
import psycopg

from tests.conftest import PASSWORD, unique


async def test_login_devuelve_sesion_y_usuario(make_user: Any, client: httpx.AsyncClient) -> None:
    acc = await make_user()
    r = await client.post("/auth/login", json={"email": acc.email.upper(), "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["user"]["user_id"] == acc.user_id
    assert body["user"]["memberships"] == []
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert r.status_code == 200 and r.json()["email"] == acc.email


async def test_password_guardada_con_argon2id(
    make_user: Any, sql_admin: psycopg.Connection[Any]
) -> None:
    acc = await make_user()
    stored = sql_admin.execute(
        "SELECT password_hash FROM users WHERE user_id = %s", (acc.user_id,)
    ).fetchone()[0]
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


async def test_login_fallido_401_problem_json_y_auditado(
    make_user: Any, client: httpx.AsyncClient, sql_admin: psycopg.Connection[Any]
) -> None:
    acc = await make_user()
    r = await client.post("/auth/login", json={"email": acc.email, "password": "mala"})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["status"] == 401
    r2 = await client.post("/auth/login", json={"email": "nadie@example.org", "password": "x"})
    assert r2.status_code == 401 and r2.json()["detail"] == r.json()["detail"]
    reasons = [
        row[0]
        for row in sql_admin.execute(
            "SELECT details->>'reason' FROM audit_events WHERE event_type = 'LOGIN_FAILED' "
            "AND details->>'email' IN (%s, 'nadie@example.org') ORDER BY audit_event_id",
            (acc.email,),
        ).fetchall()
    ]
    assert reasons[-2:] == ["BAD_PASSWORD", "UNKNOWN_EMAIL"]


async def test_bloqueo_tras_intentos_fallidos(make_user: Any, client: httpx.AsyncClient) -> None:
    acc = await make_user()
    for _ in range(5):
        assert (
            await client.post("/auth/login", json={"email": acc.email, "password": "mala"})
        ).status_code == 401
    r = await client.post("/auth/login", json={"email": acc.email, "password": PASSWORD})
    assert r.status_code == 429 and "Retry-After" in r.headers


async def test_refresh_rota_y_reutilizar_revoca_la_familia(
    make_user: Any, client: httpx.AsyncClient, sql_admin: psycopg.Connection[Any]
) -> None:
    acc = await make_user()
    r1 = await client.post("/auth/refresh", json={"refresh_token": acc.refresh})
    assert r1.status_code == 200
    new_refresh = r1.json()["refresh_token"]
    assert new_refresh != acc.refresh
    # El token viejo vuelve a aparecer: se asume robo y se corta toda la familia.
    r2 = await client.post("/auth/refresh", json={"refresh_token": acc.refresh})
    assert r2.status_code == 401
    r3 = await client.post("/auth/refresh", json={"refresh_token": new_refresh})
    assert r3.status_code == 401
    sev = sql_admin.execute(
        "SELECT severity FROM audit_events WHERE event_type = 'REFRESH_TOKEN_REUSE' "
        "AND (details->>'user_id')::bigint = %s",
        (acc.user_id,),
    ).fetchone()
    assert sev == ("CRITICAL",)
    stored = sql_admin.execute(
        "SELECT count(*) FROM auth_refresh_tokens WHERE user_id = %s AND token_sha256 = "
        "sha256(convert_to(%s, 'UTF8'))",
        (acc.user_id, new_refresh),
    ).fetchone()
    assert stored == (1,)  # solo se guarda el hash
    assert sql_admin.execute(
        "SELECT count(*) FROM auth_refresh_tokens WHERE user_id = %s AND revoked_at IS NULL",
        (acc.user_id,),
    ).fetchone() == (0,)


async def test_logout_revoca_el_refresh(make_user: Any, client: httpx.AsyncClient) -> None:
    acc = await make_user()
    r = await client.post("/auth/logout", headers=acc.h, json={"refresh_token": acc.refresh})
    assert r.status_code == 204
    r = await client.post("/auth/refresh", json={"refresh_token": acc.refresh})
    assert r.status_code == 401


async def test_cambio_de_password_revoca_sesiones(
    make_user: Any, client: httpx.AsyncClient
) -> None:
    acc = await make_user()
    r = await client.post(
        "/auth/change-password",
        headers=acc.h,
        json={"current_password": PASSWORD, "new_password": "otra-clave-larga-1"},
    )
    assert r.status_code == 204
    assert (
        await client.post("/auth/refresh", json={"refresh_token": acc.refresh})
    ).status_code == 401
    r = await client.post(
        "/auth/login", json={"email": acc.email, "password": "otra-clave-larga-1"}
    )
    assert r.status_code == 200
    r = await client.post(
        "/auth/change-password",
        headers=acc.h,
        json={"current_password": "mala", "new_password": "otra-clave-larga-2"},
    )
    assert r.status_code == 401


async def test_usuario_desactivado_pierde_acceso_al_momento(
    make_user: Any, client: httpx.AsyncClient
) -> None:
    admin = await make_user(admin=True)
    acc = await make_user()
    assert (await client.get("/auth/me", headers=acc.h)).status_code == 200
    r = await client.patch(f"/users/{acc.user_id}", headers=admin.h, json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert (await client.get("/auth/me", headers=acc.h)).status_code == 401
    assert (
        await client.post("/auth/refresh", json={"refresh_token": acc.refresh})
    ).status_code == 401
    r = await client.post("/auth/login", json={"email": acc.email, "password": PASSWORD})
    assert r.status_code == 401


async def test_jwt_manipulado_o_ajeno_se_rechaza(
    make_user: Any, client: httpx.AsyncClient, settings: Any
) -> None:
    acc = await make_user()
    secret = settings.jwt_secret.get_secret_value()
    now = int(time.time())
    base = {
        "sub": str(acc.user_id),
        "iat": now,
        "exp": now + 60,
        "jti": unique("j"),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "typ": "access",
    }
    cases = [
        jwt.encode({**base, "aud": "otra-api"}, secret, algorithm="HS256"),
        jwt.encode({**base, "exp": now - 60}, secret, algorithm="HS256"),
        jwt.encode({**base, "typ": "refresh"}, secret, algorithm="HS256"),
        jwt.encode(base, "otro-secreto-de-al-menos-32-caracteres!!", algorithm="HS256"),
        jwt.encode(base, None, algorithm="none"),
        acc.token[:-2] + ("AA" if not acc.token.endswith("AA") else "BB"),
    ]
    for token in cases:
        r = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, token
    assert (await client.get("/auth/me")).status_code == 401
    good = jwt.encode(base, secret, algorithm="HS256")
    assert (
        await client.get("/auth/me", headers={"Authorization": f"Bearer {good}"})
    ).status_code == 200


async def test_validacion_devuelve_problem_json(client: httpx.AsyncClient) -> None:
    r = await client.post("/auth/login", json={"email": "no-es-email", "password": "x", "extra": 1})
    assert r.status_code == 422
    body = r.json()
    assert r.headers["content-type"].startswith("application/problem+json")
    assert {e["field"] for e in body["errors"]} >= {"email", "extra"}
