"""Cursores opacos para paginación por clave (keyset).

Un cursor guarda la última clave de orden devuelta y una huella de los filtros
de la consulta. Reutilizarlo con filtros distintos es un error (400), para que
una página nunca mezcle dos consultas. El cursor no es un secreto ni da acceso:
el filtro de tenant se aplica siempre en la consulta.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status

_VERSION = 1


def filters_fingerprint(filters: dict[str, Any]) -> str:
    canonical = json.dumps(filters, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _encode_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"t": value.isoformat()}
    return value


def _decode_value(value: Any) -> Any:
    if isinstance(value, dict) and set(value) == {"t"}:
        return datetime.fromisoformat(value["t"])
    return value


def encode_cursor(key: tuple[Any, ...], filters: dict[str, Any]) -> str:
    body = {"v": _VERSION, "f": filters_fingerprint(filters), "k": [_encode_value(k) for k in key]}
    raw = json.dumps(body, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, filters: dict[str, Any], arity: int) -> tuple[Any, ...]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        body = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if body.get("v") != _VERSION:
            raise ValueError("versión")
        key = tuple(_decode_value(k) for k in body["k"])
        if len(key) != arity:
            raise ValueError("aridad")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Cursor inválido") from exc
    if body.get("f") != filters_fingerprint(filters):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="El cursor pertenece a otra consulta (filtros distintos)",
        )
    return key
