"""Entorno de Alembic para el worker.

La URL se lee de DATABASE_URL; nunca se imprime. Solo modo online.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None


def _normalize_database_url(url: str) -> str:
    """Convierte postgresql:// a postgresql+psycopg:// para SQLAlchemy."""
    if url.startswith("postgresql+psycopg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    return url


def _get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL no está definida; Alembic necesita la URL de PostgreSQL."
        )
    return _normalize_database_url(url)


def run_migrations_offline() -> None:
    """El worker solo soporta migraciones online."""
    raise RuntimeError("Este proyecto no soporta migraciones offline; usa modo online.")


def run_migrations_online() -> None:
    """Ejecuta migraciones en modo online con una conexión real."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _get_database_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            transaction_per_migration=True,
        )

        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
