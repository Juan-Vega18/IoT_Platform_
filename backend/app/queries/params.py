"""Validación común de parámetros de consulta."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from fastapi import HTTPException


class TimeAxis(StrEnum):
    """Eje de orden y de filtro de una serie.

    - ``device``: ``observations.device_utc`` (instante de la toma según el nodo).
      Excluye las observaciones sin tiempo del dispositivo (``NO_DEVICE_TIME``).
    - ``server``: ``observations.server_received_at`` (primera recepción en el worker).
    - ``sequence``: ``(boot_counter, sample_sequence)``, el orden de toma del nodo.
    """

    device = "device"
    server = "server"
    sequence = "sequence"


class SortOrder(StrEnum):
    asc = "asc"
    desc = "desc"


class TimeQuality(StrEnum):
    SYNCED = "SYNCED"
    UNSYNCED = "UNSYNCED"
    NO_DEVICE_TIME = "NO_DEVICE_TIME"


class DeliveryType(StrEnum):
    LIVE = "LIVE"
    BACKLOG = "BACKLOG"


class Classification(StrEnum):
    NEW = "NEW"
    GAP = "GAP"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    DUPLICATED = "DUPLICATED"
    IDENTITY_CONFLICT = "IDENTITY_CONFLICT"


class ValidationStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


def require_aware(name: str, value: datetime | None) -> datetime | None:
    """Los instantes deben llevar zona (``Z`` u offset); se normalizan a UTC."""
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise HTTPException(
            422,
            detail=f"'{name}' debe llevar zona horaria (por ejemplo 2026-12-02T18:00:00Z)",
        )
    return value.astimezone(UTC)


def check_range(start: datetime | None, end: datetime | None) -> None:
    if start is not None and end is not None and start >= end:
        raise HTTPException(422, detail="'from' debe ser anterior a 'to'")


def utc_iso(value: datetime | None) -> str | None:
    """RFC 3339 en UTC con microsegundos y sufijo Z."""
    if value is None:
        return None
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
