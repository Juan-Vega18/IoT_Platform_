"""Aplicación FastAPI de la plataforma IoT (``backend/``).

La API no se suscribe a MQTT (AGENTS.md §7.6): la ingesta es del worker. Aquí solo hay
identidad (usuarios, tenants), catálogo (nodos, tipos de dispositivo, credenciales MQTT)
y, si está presente, la API de consultas de solo lectura (``app.queries``).
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_sessionmaker
from app.core.errors import install_problem_handlers
from app.routers import auth, device_types, nodes, tenants, users

API_PREFIX = "/api/v1"
log = logging.getLogger(__name__)


def _optional_router(module: str) -> APIRouter | None:
    """Incluye routers de otros paquetes de la API si existen (p. ej. app.queries)."""
    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name and module.startswith(exc.name):
            return None
        raise
    router: APIRouter = mod.router
    return router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title="Plataforma metrológica IoT: API",
        version="0.1.0",
        description=(
            "API HTTP de la plataforma. Identidad de observación innegociable "
            "(node_id, boot_counter, sample_sequence); la evidencia es de solo lectura. "
            "Errores en application/problem+json (RFC 9457)."
        ),
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    install_problem_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
        )

    for router in (auth.router, users.router, tenants.router, device_types.router, nodes.router):
        app.include_router(router, prefix=API_PREFIX)
    for module in ("app.queries.router", "app.analysis.router", "app.charts.router"):
        optional = _optional_router(module)
        if optional is not None:
            app.include_router(optional, prefix=API_PREFIX)
    onboarding = importlib.import_module("app.onboarding.router")
    app.include_router(onboarding.router, prefix=API_PREFIX)
    app.include_router(onboarding.sim_router, prefix=API_PREFIX)

    @app.get(f"{API_PREFIX}/health", tags=["meta"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
