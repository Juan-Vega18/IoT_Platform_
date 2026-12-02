"""Motor y sesiones de PostgreSQL (SQLAlchemy 2 async sobre psycopg 3)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.async_database_url(),
        pool_size=settings.db_pool_size,
        pool_pre_ping=True,
        # La API trabaja siempre en UTC; los tiempos se guardan como timestamptz.
        connect_args={"options": "-c timezone=UTC -c application_name=iot-api"},
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
