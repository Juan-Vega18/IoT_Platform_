"""Tipos del contrato de mensajes v1 (ADR-003).

El validador es puro: recibe bytes y devuelve un ``Accepted`` o un ``Rejected``.
Estos tipos son la frontera entre el validador y la persistencia (ADR-004).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

MessageType = Literal["telemetry", "status"]
TopicKind = Literal["telemetry", "status"]
NodeStatus = Literal["active", "retired"]


class RejectionCode(StrEnum):
    """Códigos de rechazo de ``raw_messages.rejection_code`` (ADR-004 §5)."""

    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    INVALID_UTF8 = "INVALID_UTF8"
    INVALID_JSON = "INVALID_JSON"
    DUPLICATE_KEYS = "DUPLICATE_KEYS"
    ENVELOPE_INVALID = "ENVELOPE_INVALID"
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    TOPIC_INVALID = "TOPIC_INVALID"
    TOPIC_NODE_MISMATCH = "TOPIC_NODE_MISMATCH"
    TOPIC_TENANT_MISMATCH = "TOPIC_TENANT_MISMATCH"
    UNKNOWN_NODE = "UNKNOWN_NODE"
    NODE_RETIRED = "NODE_RETIRED"
    DEVICE_TYPE_MISMATCH = "DEVICE_TYPE_MISMATCH"
    DATA_SCHEMA_INVALID = "DATA_SCHEMA_INVALID"
    TIME_INCONSISTENT = "TIME_INCONSISTENT"


class TimeQuality(StrEnum):
    """Calidad temporal derivada de lo que declara el nodo (ADR-003 §4)."""

    SYNCED = "SYNCED"
    UNSYNCED = "UNSYNCED"
    NO_DEVICE_TIME = "NO_DEVICE_TIME"


@dataclass(frozen=True, slots=True)
class TopicInfo:
    """Datos extraídos de un topic ``iot/v1/{tenant}/{node}/{kind}``."""

    tenant_id: str
    node_id: str
    kind: TopicKind


@dataclass(frozen=True, slots=True)
class Identity:
    """Identidad global de una observación (ADR-003 §5)."""

    node_id: str
    boot_counter: int
    sample_sequence: int


@dataclass(frozen=True, slots=True)
class Accepted:
    """Mensaje que cumple el contrato v1 y puede convertirse en observación."""

    topic: TopicInfo
    message_type: MessageType
    envelope: dict[str, Any]
    identity: Identity | None
    time_quality: TimeQuality | None
    device_utc_raw: str | None
    device_utc: datetime | None
    schema_version: str
    device_type_id: str
    device_type_version: int
    delivery_type: str


@dataclass(frozen=True, slots=True)
class Rejected:
    """Mensaje que no cumple el contrato; se conserva para auditoría (ADR-004)."""

    code: RejectionCode
    detail: dict[str, Any]
    topic_node_id: str | None = None
    node_id: str | None = None
    boot_counter: int | None = None
    sample_sequence: int | None = None
