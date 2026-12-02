"""Carga de los esquemas JSON normativos incluidos en el paquete.

Las copias de ``docs/contracts/v1/`` viven en ``worker.contract/schemas/`` y se
leen con :mod:`importlib.resources` para que funcionen también desde un wheel.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import lru_cache
from importlib import resources
from importlib.resources.abc import Traversable
from typing import Any, cast

# ``<device_type_id>.v<version>.schema.json`` (versión inmutable, ADR-003 §7).
_DEVICE_TYPE_SCHEMA_RE = re.compile(
    r"^(?P<device_type_id>[a-z0-9][a-z0-9-]{2,63})\.v(?P<version>[1-9][0-9]*)\.schema\.json$"
)


def schemas_root() -> Traversable:
    """Devuelve la raíz de las copias empaquetadas de ``docs/contracts/v1``."""
    return resources.files("worker.contract").joinpath("schemas")


def _load_json(path: Traversable) -> dict[str, Any]:
    """Lee un objeto JSON de un recurso del paquete."""
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def envelope_schema() -> Mapping[str, Any]:
    """Esquema del sobre común v1 (``envelope.schema.json``)."""
    return _load_json(schemas_root().joinpath("envelope.schema.json"))


@lru_cache(maxsize=1)
def bundled_device_type_schemas() -> Mapping[tuple[str, int], Mapping[str, Any]]:
    """Esquemas de ``data`` incluidos, indexados por ``(id, versión)``."""
    root = schemas_root().joinpath("device-types")
    schemas: dict[tuple[str, int], Mapping[str, Any]] = {}
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if not entry.is_file():
            continue
        match = _DEVICE_TYPE_SCHEMA_RE.fullmatch(entry.name)
        if match is None:
            continue
        key = (match.group("device_type_id"), int(match.group("version")))
        schemas[key] = _load_json(entry)
    return schemas
