"""Genera backend/openapi.json sin base de datos.

cd backend && python scripts/export_openapi.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def main() -> None:
    settings = Settings(
        database_url="postgresql://openapi@localhost/openapi",  # type: ignore[arg-type]
        jwt_secret="solo-para-generar-el-openapi-0123456789",  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
    )
    spec = create_app(settings).openapi()
    out = BACKEND / "openapi.json"
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{out.relative_to(BACKEND)}: {len(spec['paths'])} rutas")


if __name__ == "__main__":
    main()
