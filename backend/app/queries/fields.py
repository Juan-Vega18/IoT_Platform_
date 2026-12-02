"""Rutas de campos dentro de ``observations.data``."""

from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

# Segmentos separados por punto; un segmento numérico indexa un array (p. ej. mq.0.vout_v).
_FIELD_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}(\.[A-Za-z0-9_-]{1,64}){0,7}$")

# ADR-003 §7 recomienda la unidad en el nombre. Se deriva del sufijo y se declara como tal.
_UNIT_SUFFIXES = {
    "_c": "°C",
    "_k": "K",
    "_pct": "%",
    "_pa": "Pa",
    "_hpa": "hPa",
    "_v": "V",
    "_mv": "mV",
    "_a": "A",
    "_ma": "mA",
    "_ohms": "Ω",
    "_ppm": "ppm",
    "_ppb": "ppb",
    "_ms": "ms",
    "_s": "s",
    "_dbm": "dBm",
    "_lux": "lx",
}


def parse_field(field: str) -> list[str]:
    if not _FIELD_RE.match(field):
        raise HTTPException(
            422,
            detail="'field' debe ser una ruta con puntos dentro de data (p. ej. temperature_c "
            "o environment.temperature_c)",
        )
    return field.split(".")


def unit_from_name(path: str) -> str | None:
    leaf = path.rsplit(".", 1)[-1].lower()
    for suffix in sorted(_UNIT_SUFFIXES, key=len, reverse=True):
        if leaf.endswith(suffix):
            return _UNIT_SUFFIXES[suffix]
    return None


def _numeric_type(schema: dict[str, Any]) -> str | None:
    t = schema.get("type")
    types = t if isinstance(t, list) else [t]
    if "integer" in types:
        return "integer"
    if "number" in types:
        return "number"
    return None


def fields_from_schema(schema: Any, prefix: str = "") -> list[dict[str, Any]]:
    """Campos numéricos de un JSON Schema (solo objetos; los arrays no se enumeran)."""
    out: list[dict[str, Any]] = []
    if not isinstance(schema, dict):
        return out
    for name, sub in (schema.get("properties") or {}).items():
        if not isinstance(sub, dict):
            continue
        path = f"{prefix}{name}"
        kind = _numeric_type(sub)
        if kind:
            out.append(
                {
                    "path": path,
                    "type": kind,
                    "unit": sub.get("x-unit") or sub.get("unit") or unit_from_name(path),
                    "description": sub.get("description") or sub.get("title"),
                }
            )
        elif sub.get("type") == "object" or "properties" in sub:
            out.extend(fields_from_schema(sub, f"{path}."))
    return out


def fields_from_sample(data: Any, prefix: str = "") -> list[dict[str, Any]]:
    """Hojas numéricas de un ``data`` real (para esquemas abiertos sin ``properties``)."""
    out: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        return out
    for name, value in data.items():
        path = f"{prefix}{name}"
        if isinstance(value, bool):
            continue
        if isinstance(value, int | float):
            out.append(
                {
                    "path": path,
                    "type": "integer" if isinstance(value, int) else "number",
                    "unit": unit_from_name(path),
                    "description": "Detectado en la última observación (no está en el esquema)",
                }
            )
        elif isinstance(value, dict):
            out.extend(fields_from_sample(value, f"{path}."))
    return out
