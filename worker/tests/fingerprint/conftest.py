"""Fixtures de las pruebas de la huella de observación (T2.5)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest


def base_envelope() -> dict[str, Any]:
    """Sobre v1 completo y válido que sirve de punto de partida."""
    return {
        "schema_version": "1.0",
        "message_type": "telemetry",
        "device_type": {"id": "generic-env", "version": 1},
        "node": {
            "id": "lab-a-node-001",
            "boot_counter": 12,
            "firmware": "fw-1.2.3",
            "reset_reason": "POWER_ON",
        },
        "sampling": {"sample_sequence": 4812, "period_ms": 60000},
        "time": {
            "source": "NTP",
            "device_utc": "2026-12-02T18:00:00.123456Z",
            "uptime_ms": 3600123,
            "last_sync_utc": "2026-12-02T17:00:00Z",
            "uncertainty_ms": 1.5,
        },
        "delivery": {"type": "LIVE", "attempt": 1},
        "ext": {"fabricante": "ejemplo"},
        "data": {
            "temperature_c": 21.43,
            "pressure_pa": 101325,
            "nested": {"a": 1, "b": [1, 2, 3]},
        },
    }


@pytest.fixture
def envelope() -> dict[str, Any]:
    """Sobre independiente para cada test (mutarlo no afecta a otros)."""
    return base_envelope()


@pytest.fixture
def make_envelope() -> Callable[..., dict[str, Any]]:
    """Fábrica de sobres con ``data`` propio y claves de primer nivel sustituidas."""

    def _make(*, data: dict[str, Any] | None = None, **overrides: Any) -> dict[str, Any]:
        envelope = base_envelope()
        if data is not None:
            envelope["data"] = copy.deepcopy(data)
        envelope.update(copy.deepcopy(overrides))
        return envelope

    return _make
