"""Fixtures de integración de la API de consultas.

Los nombres llevan prefijo ``q_`` para no tapar las fixtures de ``backend/tests/conftest.py``
(módulo de login), que usa ``test_e2e_auth.py``.

Necesitan PostgreSQL 16 (``infra/docker-compose.test.yml``, puerto 55432). Crean una
BD temporal, aplican la cadena de migraciones del worker (0001…0003) y conectan la
API **con el rol ``iot_api``** (``SET ROLE``), para comprobar que los permisos de
ADR-004 §6 bastan y que la API no puede escribir evidencia.

La autenticación real es del módulo de login (``app.core.deps``); aquí se sustituye
por un usuario de prueba elegido con la cabecera ``X-Test-User`` (email).
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.queries import deps
from app.queries.router import router

from . import seed

REPO = Path(__file__).resolve().parents[3]
WORKER_DIR = REPO / "worker"
DEFAULT_ADMIN_URL = "postgresql://iot_test:iot_test_only@127.0.0.1:55432/iot_test"


def admin_url() -> str:
    url = os.environ.get("IOT_TEST_PG_ADMIN_URL", DEFAULT_ADMIN_URL)
    try:
        with psycopg.connect(url, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # pragma: no cover - depende de la infra
        if os.environ.get("IOT_TEST_REQUIRE_INFRA") == "1":
            pytest.fail(f"PostgreSQL no disponible: {exc}")
        pytest.skip(f"PostgreSQL no disponible: {exc}")
    return url


def with_db(url: str, dbname: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, f"/{dbname}", p.query, p.fragment))


def migrate(db_url: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=WORKER_DIR,
        env={**os.environ, "DATABASE_URL": db_url},
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="session")
def q_database() -> Iterator[tuple[str, dict[str, Any]]]:
    """BD temporal migrada y sembrada con ``seed.seed_standard``."""
    root = admin_url()
    name = f"q_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(root, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    url = with_db(root, name)
    try:
        migrate(url)
        with psycopg.connect(url) as conn:
            ids = seed.seed_standard(conn)
            conn.commit()
        yield url, ids
    finally:
        with psycopg.connect(root, autocommit=True) as c:
            c.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (name,),
            )
            c.execute(f'DROP DATABASE IF EXISTS "{name}"')


@dataclass
class TestUser:
    user_id: int
    email: str
    is_platform_admin: bool = False


@pytest.fixture(scope="session")
def q_users(q_database: tuple[str, dict[str, Any]]) -> dict[str, TestUser]:
    url, _ = q_database
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT user_id, email FROM users").fetchall()
    out = {email: TestUser(uid, email) for uid, email in rows}
    out["admin"] = TestUser(-1, "admin", is_platform_admin=True)
    return out


def make_app(db_url: str, users: dict[str, TestUser]) -> FastAPI:
    engine = create_async_engine(
        "postgresql+psycopg://" + db_url.split("://", 1)[1], poolclass=NullPool
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _as_api(dbapi_conn: Any, _: Any) -> None:  # la API corre con el rol iot_api
        with dbapi_conn.cursor() as cur:
            cur.execute("SET ROLE iot_api")
        dbapi_conn.commit()

    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def get_db() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    async def get_current_user(x_test_user: str | None = Header(default=None)) -> TestUser:
        if x_test_user is None or x_test_user not in users:
            raise HTTPException(401, "sin usuario")
        return users[x_test_user]

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[deps.get_db] = get_db
    app.dependency_overrides[deps.get_current_user] = get_current_user
    return app


@pytest.fixture(scope="session")
def q_client(
    q_database: tuple[str, dict[str, Any]], q_users: dict[str, TestUser]
) -> Iterator[TestClient]:
    url, _ = q_database
    with TestClient(make_app(url, q_users)) as c:
        yield c


@pytest.fixture(scope="session")
def ids(q_database: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return q_database[1]


ANA = {"X-Test-User": "ana@lab-a.test"}
BETO = {"X-Test-User": "beto@lab-b.test"}
INACTIVE = {"X-Test-User": "inactivo@lab-a.test"}
ADMIN = {"X-Test-User": "admin"}
