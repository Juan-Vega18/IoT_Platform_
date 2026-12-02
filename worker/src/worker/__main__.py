"""Punto de entrada del worker de ingesta."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from pydantic import ValidationError

from worker.app import run
from worker.config import load_settings

_LOGGER = logging.getLogger("worker")


def _validation_error_summary(exc: ValidationError) -> str:
    """Resume los errores sin incluir los valores de entrada (pueden ser secretos)."""
    details: list[str] = []
    for error in exc.errors(include_url=False, include_input=False, include_context=False):
        location = ".".join(str(item) for item in error["loc"]) or "(modelo)"
        details.append(f"{location}: {error['msg']}")
    return "; ".join(details)


def main(argv: Sequence[str] | None = None) -> int:
    """Valida la configuración y, por defecto, inicia la ingesta."""
    parser = argparse.ArgumentParser(description="Worker de ingesta MQTT")
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Valida la configuración y sale sin iniciar la ingesta.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        settings = load_settings()
    except ValidationError as exc:
        _LOGGER.error(
            "Configuración del worker inválida: %s", _validation_error_summary(exc)
        )
        return 2
    _LOGGER.info("Configuración del worker cargada: %s", settings.safe_summary())
    return 0 if args.check_config else run(settings)


if __name__ == "__main__":
    sys.exit(main())
