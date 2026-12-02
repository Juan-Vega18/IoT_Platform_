"""Punto de entrada del worker (esqueleto de la fase 2).

En esta tarea solo se carga y registra la configuración sin secretos. El bucle
real de consumo MQTT llega en una tarea posterior.
"""

from __future__ import annotations

import logging
import sys

from pydantic import ValidationError

from worker.config import load_settings

_LOGGER = logging.getLogger("worker")


def _validation_error_summary(exc: ValidationError) -> str:
    """Resume los errores sin incluir los valores de entrada (pueden ser secretos)."""
    details: list[str] = []
    for error in exc.errors(include_url=False):
        location = ".".join(str(item) for item in error["loc"]) or "(modelo)"
        details.append(f"{location}: {error['msg']}")
    return "; ".join(details)


def main() -> int:
    """Carga la configuración; devuelve 0 si es válida y 2 si no lo es."""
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
