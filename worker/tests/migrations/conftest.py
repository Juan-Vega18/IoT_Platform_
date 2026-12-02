"""Fixtures de integración para migraciones Alembic (ADR-004)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

WORKER_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = WORKER_DIR / "alembic.ini"
DEFAULT_ADMIN_URL = "postgresql://iot_test:iot_test_only@127.0.0.1:55432/iot_test"


def _require_infra() -> str:
    admin_url = os.environ.get("IOT_TEST_PG_ADMIN_URL", DEFAULT_ADMIN_URL)
    require = os.environ.get("IOT_TEST_REQUIRE_INFRA") == "1"
    try:
        with psycopg.connect(admin_url, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # pragma: no cover - depende de la infra
        msg = f"Infra de PostgreSQL no disponible en {admin_url!r}: {exc}"
        if require:
            pytest.fail(msg)
        pytest.skip(msg)
    return admin_url


def _db_url(admin_url: str, dbname: str) -> str:
    parts = urlsplit(admin_url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", parts.query, parts.fragment))


def _alembic_config(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(WORKER_DIR / "migrations"))
    # env.py lee DATABASE_URL; también fijamos la opción por claridad.
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture
def temp_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, str, str]]:
    """Crea una BD temporal aleatoria y la elimina al final."""
    admin_url = _require_infra()
    dbname = f"t_{uuid.uuid4().hex}"
    db_url = _db_url(admin_url, dbname)

    with psycopg.connect(admin_url, autocommit=True) as admin_conn:
        admin_conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))

    monkeypatch.setenv("DATABASE_URL", db_url)
    try:
        yield admin_url, db_url, dbname
    finally:
        # Cierra conexiones residuales y elimina la BD.
        with psycopg.connect(admin_url, autocommit=True) as admin_conn:
            admin_conn.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (dbname,),
            )
            admin_conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(dbname)))


def run_upgrade(db_url: str, revision: str = "head") -> None:
    os.environ["DATABASE_URL"] = db_url
    command.upgrade(_alembic_config(db_url), revision)


def run_downgrade(db_url: str, revision: str = "base") -> None:
    os.environ["DATABASE_URL"] = db_url
    command.downgrade(_alembic_config(db_url), revision)
