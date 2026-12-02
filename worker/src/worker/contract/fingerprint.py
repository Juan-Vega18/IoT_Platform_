"""Huella canónica de una observación (ADR-003 §6).

La huella identifica la **observación** (no el envío): dos mensajes con la misma
identidad ``(node.id, node.boot_counter, sampling.sample_sequence)`` y la misma
huella son un reenvío legítimo. Solo se canonicalizan los campos que definen la
observación; ``delivery``, ``ext``, ``node.firmware``, ``node.reset_reason`` y
``schema_version`` pueden cambiar entre reenvíos y quedan fuera.

La canonicalización es JCS (RFC 8785): orden de claves por unidades UTF-16 y
formato numérico determinista. Sobre los números conviene recordar que la huella
se calcula sobre la observación **ya parseada**, no sobre los bytes crudos: los
literales ``21.5`` y ``21.50`` de un JSON producen el mismo ``float`` y, por
tanto, la misma huella. La integridad de los bytes originales la cubre el
``payload_sha256`` que se guarda aparte (ADR-003 §6).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

import rfc8785

__all__ = ["canonical_observation", "observation_sha256"]

# Claves obligatorias del sobre que forman parte de la observación. El sobre ya
# llega validado; aquí solo se comprueba que estén las que la huella necesita.
_REQUIRED_KEYS = ("device_type", "data")


def _require_key(container: Mapping[str, Any], key: str, path: str) -> Any:
    """Devuelve ``container[key]`` o lanza ``ValueError`` si falta."""
    try:
        return container[key]
    except KeyError:
        raise ValueError(f"Falta la clave obligatoria '{path}' en el sobre") from None


def _require_mapping(container: Mapping[str, Any], key: str, path: str) -> Mapping[str, Any]:
    """Devuelve un valor que debe ser un objeto JSON, o lanza ``ValueError``."""
    value = _require_key(container, key, path)
    if not isinstance(value, Mapping):
        raise ValueError(f"La clave '{path}' debe ser un objeto JSON")
    return value


def canonical_observation(envelope: Mapping[str, Any]) -> bytes:
    """Devuelve los bytes JCS (RFC 8785) de la observación contenida en el sobre.

    El objeto canonicalizado es::

        {"node": {"id": ..., "boot_counter": ...},
         "device_type": ...,
         "sampling": ...,   # solo si está presente
         "time": ...,       # solo si está presente
         "data": ...}

    Se asume un sobre ya validado contra el contrato v1; si falta alguna de las
    claves obligatorias (``node.id``, ``node.boot_counter``, ``device_type`` o
    ``data``) lanza ``ValueError``.
    """
    if not isinstance(envelope, Mapping):
        raise ValueError("El sobre debe ser un objeto JSON")

    node = _require_mapping(envelope, "node", "node")
    observation: dict[str, Any] = {
        "node": {
            "id": _require_key(node, "id", "node.id"),
            "boot_counter": _require_key(node, "boot_counter", "node.boot_counter"),
        },
    }
    for key in _REQUIRED_KEYS:
        observation[key] = _require_key(envelope, key, key)
    # ``sampling`` y ``time`` son opcionales en el sobre (ADR-003 §3); si están,
    # participan en la huella tal cual, incluidos sus subcampos.
    for key in ("sampling", "time"):
        if key in envelope:
            observation[key] = envelope[key]

    return rfc8785.dumps(observation)


def observation_sha256(envelope: Mapping[str, Any]) -> bytes:
    """Devuelve el SHA-256 (32 bytes) de la canonicalización JCS de la observación."""
    return hashlib.sha256(canonical_observation(envelope)).digest()
