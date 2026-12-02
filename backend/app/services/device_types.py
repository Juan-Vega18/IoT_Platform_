"""Validación y huella de los esquemas de ``data`` por tipo de dispositivo (ADR-003 §7)."""

from __future__ import annotations

import hashlib
from typing import Any

import rfc8785
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

MAX_SCHEMA_BYTES = 256 * 1024


def schema_sha256(schema: dict[str, Any]) -> bytes:
    """SHA-256 de la forma canónica JCS (RFC 8785), igual que la huella de ADR-003."""
    return hashlib.sha256(rfc8785.dumps(schema)).digest()


def check_data_schema(schema: dict[str, Any]) -> list[dict[str, str]]:
    """Devuelve la lista de errores (vacía si el esquema es aceptable)."""
    errors: list[dict[str, str]] = []
    try:
        canonical = rfc8785.dumps(schema)
    except (rfc8785.CanonicalizationError, TypeError, ValueError) as exc:
        return [{"field": "data_schema", "message": f"No es JSON canónico: {exc}"}]
    if len(canonical) > MAX_SCHEMA_BYTES:
        errors.append({"field": "data_schema", "message": "El esquema supera 256 KiB"})
    declared = schema.get("$schema")
    if declared is not None and declared != "https://json-schema.org/draft/2020-12/schema":
        errors.append(
            {"field": "data_schema.$schema", "message": "Solo se admite JSON Schema 2020-12"}
        )
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        path = ".".join(str(p) for p in exc.path)
        errors.append(
            {"field": "data_schema" + (f".{path}" if path else ""), "message": exc.message}
        )
    if schema.get("type") != "object":
        errors.append(
            {
                "field": "data_schema.type",
                "message": "data es un objeto (ADR-003): el esquema debe tener type 'object'",
            }
        )
    return errors
