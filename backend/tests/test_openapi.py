"""El OpenAPI versionado en backend/openapi.json coincide con el de la app."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import Settings
from app.main import create_app

OPENAPI = Path(__file__).resolve().parents[1] / "openapi.json"


def test_openapi_al_dia(settings: Settings) -> None:
    current = create_app(settings).openapi()
    stored = json.loads(OPENAPI.read_text(encoding="utf-8"))
    assert stored == json.loads(json.dumps(current)), (
        "Regenera con: python scripts/export_openapi.py"
    )
