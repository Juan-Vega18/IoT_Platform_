"""Entorno de Alembic de la API.

La URL se lee de IOT_API_MIGRATION_DATABASE_URL (o DATABASE_URL); nunca se imprime.
Usa la tabla de versiones ``alembic_version_api``, separada de la del worker.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

VERSION_TABLE = "alembic_version_api"


def _normalize(url: str) -> str:
    for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def _database_url() -> str:
    url = (
        os.environ.get("IOT_API_MIGRATION_DATABASE_URL", "").strip()
        or os.environ.get("DATABASE_URL", "").strip()
    )
    if not url:
        raise RuntimeError(
            "Define IOT_API_MIGRATION_DATABASE_URL (o DATABASE_URL) para migrar la API."
        )
    return _normalize(url)


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()
    engine = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=None,
            version_table=VERSION_TABLE,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Solo se soportan migraciones online.")
run_migrations_online()
