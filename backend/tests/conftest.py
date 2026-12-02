"""Fixtures de integración: PostgreSQL 16 real (infra/docker-compose.test.yml).

    docker compose -f infra/docker-compose.test.yml up -d postgres
    cd backend && pytest

Se crea una base temporal por sesión de tests, se aplican las migraciones del worker
(ADR-004/006) y luego las de la API, y la app se conecta con un login que solo es
miembro de ``iot_api`` (ADR-004 §6), igual que en producción.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from app.core.config import Settings
from app.core.security import hash_password
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
DEFAULT_ADMIN_URL = "postgresql://iot_test:iot_test_only@127.0.0.1:55432/iot_test"
API_LOGIN = "iot_api_test_login"
API_LOGIN_PASSWORD = "iot_api_test_only"  # noqa: S105 - solo para la BD de tests
PASSWORD = "contraseña-de-prueba-larga"  # noqa: S105


def _with_db(url: str, dbname: str, user: str | None = None, password: str | None = None) -> str:
    parts = urlsplit(url)
    netloc = parts.netloc
    if user is not None:
        host = netloc.rsplit("@", 1)[-1]
        netloc = f"{user}:{password}@{host}"
    return urlunsplit((parts.scheme, netloc, f"/{dbname}", parts.query, parts.fragment))


def _migrate(config_path: Path, db_url: str, env_var: str) -> None:
    os.environ[env_var] = db_url
    cfg = Config(str(config_path))
    cfg.set_main_option("script_location", str(config_path.parent / "migrations"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def database() -> Iterator[dict[str, str]]:
    admin_url = os.environ.get("IOT_TEST_PG_ADMIN_URL", DEFAULT_ADMIN_URL)
    try:
        with psycopg.connect(admin_url, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # pragma: no cover - depende de la infra
        msg = f"PostgreSQL de tests no disponible: {exc}"
        if os.environ.get("IOT_TEST_REQUIRE_INFRA") == "1":
            pytest.fail(msg)
        pytest.skip(msg)

    dbname = f"api_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    db_url = _with_db(admin_url, dbname)
    try:
        _migrate(REPO_DIR / "worker" / "alembic.ini", db_url, "DATABASE_URL")
        _migrate(BACKEND_DIR / "alembic.ini", db_url, "IOT_API_MIGRATION_DATABASE_URL")
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                sql.SQL(
                    "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = {r}) THEN "
                    "CREATE ROLE {i} LOGIN PASSWORD {p} IN ROLE iot_api; END IF; END $$"
                ).format(
                    r=sql.Literal(API_LOGIN),
                    i=sql.Identifier(API_LOGIN),
                    p=sql.Literal(API_LOGIN_PASSWORD),
                )
            )
        yield {
            "admin": db_url,
            "api": _with_db(admin_url, dbname, API_LOGIN, API_LOGIN_PASSWORD),
        }
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (dbname,),
            )
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(dbname)))


@pytest.fixture(scope="session")
def settings(database: dict[str, str]) -> Settings:
    return Settings(
        database_url=database["api"],  # type: ignore[arg-type]
        jwt_secret="secreto-de-tests-con-mas-de-32-caracteres",  # type: ignore[arg-type]
        login_max_failures=5,
        mqtt_broker_host="broker.test",
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def sql_admin(database: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    """Conexión de superusuario para preparar evidencia o inspeccionar la BD."""
    with psycopg.connect(database["admin"], autocommit=True) as conn:
        yield conn


@pytest.fixture
def sql_api(database: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    """Conexión con el mismo rol que la API (iot_api)."""
    with psycopg.connect(database["api"], autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session")
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
            yield c


@dataclass
class Account:
    user_id: int
    email: str
    token: str
    refresh: str

    @property
    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


@pytest.fixture
def make_user(sql_admin: psycopg.Connection[Any], client: httpx.AsyncClient) -> Any:
    async def _make(*, admin: bool = False, email: str | None = None) -> Account:
        email = email or f"{unique('u')}@example.org"
        uid = sql_admin.execute(
            "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING user_id",
            (email, hash_password(PASSWORD)),
        ).fetchone()[0]  # type: ignore[index]
        if admin:
            sql_admin.execute("INSERT INTO platform_admins (user_id) VALUES (%s)", (uid,))
        r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        body = r.json()
        return Account(uid, email, body["access_token"], body["refresh_token"])

    return _make


GENERIC_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["temperature_c"],
    "properties": {"temperature_c": {"type": ["number", "null"]}},
}


@pytest.fixture
async def world(make_user: Any, client: httpx.AsyncClient) -> dict[str, Any]:
    """Un tenant con owner, operator y viewer, y un tipo de dispositivo publicado."""
    admin = await make_user(admin=True)
    owner = await make_user()
    operator = await make_user()
    viewer = await make_user()
    outsider = await make_user()
    tenant_id = unique("lab")
    r = await client.post(
        "/tenants",
        headers=admin.h,
        json={"tenant_id": tenant_id, "name": "Laboratorio", "owner_user_id": owner.user_id},
    )
    assert r.status_code == 201, r.text
    for acc, role in ((operator, "operator"), (viewer, "viewer")):
        r = await client.put(
            f"/tenants/{tenant_id}/members/{acc.user_id}", headers=owner.h, json={"role": role}
        )
        assert r.status_code == 200, r.text
    dt_id = unique("dt")
    r = await client.post(
        "/device-types",
        headers=admin.h,
        json={"device_type_id": dt_id, "version": 1, "data_schema": GENERIC_SCHEMA},
    )
    assert r.status_code == 201, r.text
    return {
        "admin": admin,
        "owner": owner,
        "operator": operator,
        "viewer": viewer,
        "outsider": outsider,
        "tenant_id": tenant_id,
        "device_type_id": dt_id,
    }
