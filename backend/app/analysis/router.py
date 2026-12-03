"""Rutas del análisis libre. Montaje: ``app.include_router(router, prefix="/api/v1")``."""

from __future__ import annotations

from fastapi import APIRouter

from .explorer import router as explorer_router
from .live import router as live_router
from .xy import router as xy_router

router = APIRouter(tags=["análisis"])
router.include_router(explorer_router)
router.include_router(xy_router)
router.include_router(live_router)
