"""Nodos simulados: la API guarda la configuración deseada; ``simulator/`` la ejecuta.

La API no publica en MQTT (AGENTS.md §7.6). Un nodo simulado es un nodo normal del
registro: sus mensajes recorren broker → worker → PostgreSQL como los de uno físico y se
distinguen por su ficha (``hardware.platform = 'simulated'``).
"""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from app.onboarding.schemas import SimConfig, SimulationPreviewField

MAX_RUNNING_PER_TENANT = 10


def _kinds(prop: dict[str, Any]) -> list[str]:
    types = prop.get("type")
    return [types] if isinstance(types, str) else list(types or [])


def schema_fields(schema: dict[str, Any]) -> list[SimulationPreviewField]:
    required = set(schema.get("required") or [])
    out: list[SimulationPreviewField] = []
    for name, prop in (schema.get("properties") or {}).items():
        prop = prop or {}
        kinds = _kinds(prop)
        low = prop.get("minimum", prop.get("exclusiveMinimum"))
        high = prop.get("maximum", prop.get("exclusiveMaximum"))
        out.append(
            SimulationPreviewField(
                name=name,
                numeric="number" in kinds or "integer" in kinds,
                nullable="null" in kinds,
                minimum=float(low) if isinstance(low, int | float) else None,
                maximum=float(high) if isinstance(high, int | float) else None,
                required=name in required,
                enum=list(prop["enum"]) if isinstance(prop.get("enum"), list) else None,
            )
        )
    return out


def check_config(
    config: SimConfig, schema: dict[str, Any]
) -> tuple[list[dict[str, str]], list[str]]:
    """Errores (la config produciría mensajes que el worker rechaza) y avisos.

    Se comprueban los extremos de la onda (base ± amplitud) y, si hay nulos, el ``null``.
    El ruido gaussiano puede salirse del rango: eso es un aviso, no un error.
    """
    errors: list[dict[str, str]] = []
    warnings: list[str] = []
    validator = Draft202012Validator(schema)

    def sample(pick: str) -> dict[str, Any]:
        data: dict[str, Any] = dict(config.constants)
        for f in config.fields:
            value = {"low": f.base - f.amplitude, "high": f.base + f.amplitude}.get(pick, f.base)
            data[f.name] = None if pick == "null" else round(value, f.decimals)
        return data

    picks = ["base", "low", "high"]
    if any(f.null_rate > 0 for f in config.fields):
        picks.append("null")
    seen: set[str] = set()
    for pick in picks:
        for err in validator.iter_errors(sample(pick)):
            path = ".".join(str(p) for p in err.absolute_path) or "data"
            key = f"{path}:{err.message}"
            if key in seen:
                continue
            seen.add(key)
            field = f"config.fields.{path}" if path != "data" else "config"
            label = {
                "base": "valor base",
                "low": "mínimo de la onda",
                "high": "máximo de la onda",
                "null": "valor nulo",
            }[pick]
            errors.append({"field": field, "message": f"Con el {label}: {err.message}"})

    by_name = {f.name: f for f in schema_fields(schema)}
    for f in config.fields:
        info = by_name.get(f.name)
        if info is None or not info.numeric:
            continue
        if f.noise_sd > 0:
            low = f.base - f.amplitude - 3 * f.noise_sd
            high = f.base + f.amplitude + 3 * f.noise_sd
            if (info.minimum is not None and low < info.minimum) or (
                info.maximum is not None and high > info.maximum
            ):
                warnings.append(
                    f"{f.name}: con ruido de {f.noise_sd} algunas muestras pueden salir del "
                    "rango del esquema y el worker las rechazará (DATA_SCHEMA_INVALID)."
                )
    if config.rate_hz > 1 and (config.reboot_every_s or config.outage_every_s):
        warnings.append(
            "Con más de 1 Hz y cortes simulados, el broker gratuito (cola ~1000 mensajes) puede "
            "llenarse si el worker se detiene."
        )
    return errors, warnings
