"""Calidad temporal derivada y coherencia de ``time`` (ADR-003 §4)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC
from typing import Any

import pytest

from worker.contract.registry import InMemoryRegistry
from worker.contract.types import Accepted, Rejected, RejectionCode, TimeQuality
from worker.contract.validator import validate


@pytest.mark.parametrize(
    ("source", "device_utc", "expected"),
    [
        ("NTP", "2026-12-02T18:00:00Z", TimeQuality.SYNCED),
        ("GPS", "2026-12-02T18:00:00.5Z", TimeQuality.SYNCED),
        ("RTC", "2026-12-02T18:00:00.123Z", TimeQuality.UNSYNCED),
        ("ESTIMATED", "2026-12-02T18:00:00Z", TimeQuality.UNSYNCED),
        ("NONE", None, TimeQuality.NO_DEVICE_TIME),
    ],
    ids=["NTP", "GPS", "RTC", "ESTIMATED", "NONE"],
)
def test_calidad_temporal_de_las_cinco_fuentes(
    source: str,
    device_utc: str | None,
    expected: TimeQuality,
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["time"] = {"source": source}
    if device_utc is not None:
        payload["time"]["device_utc"] = device_utc

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Accepted), result
    assert result.time_quality is expected
    if device_utc is None:
        assert result.device_utc_raw is None
        assert result.device_utc is None
    else:
        assert result.device_utc_raw == device_utc
        assert result.device_utc is not None
        assert result.device_utc.tzinfo is UTC


def test_device_utc_conserva_microsegundos(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["time"] = {
        "source": "NTP",
        "device_utc": "2026-12-02T18:00:01.123456Z",
    }

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Accepted), result
    assert result.device_utc_raw == "2026-12-02T18:00:01.123456Z"
    assert result.device_utc is not None
    assert result.device_utc.microsecond == 123456
    assert result.device_utc.second == 1


def test_none_con_device_utc_es_inconsistente(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["time"] = {"source": "NONE", "device_utc": "2026-12-02T18:00:00Z"}

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.TIME_INCONSISTENT
    assert result.detail["path"] == "$.time.device_utc"


def test_fecha_imposible_es_inconsistente(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["time"] = {"source": "NTP", "device_utc": "2026-13-02T18:00:00Z"}

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.TIME_INCONSISTENT
    assert result.detail["path"] == "$.time.device_utc"
