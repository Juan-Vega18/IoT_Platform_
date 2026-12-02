"""Regresiones de la revisión de T2.3 (ADR-003 §3 y ADR-004 §4)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import pytest

from worker.contract import validator
from worker.contract.registry import InMemoryRegistry
from worker.contract.types import Accepted, Rejected, RejectionCode
from worker.contract.validator import validate


@pytest.mark.parametrize("value", [99_999_999_999_999_999_999_999, -1])
@pytest.mark.parametrize(
    "code",
    [
        RejectionCode.PAYLOAD_TOO_LARGE,
        RejectionCode.TOPIC_INVALID,
        RejectionCode.INVALID_JSON,
        RejectionCode.DUPLICATE_KEYS,
        RejectionCode.ENVELOPE_INVALID,
    ],
)
def test_rechazo_omite_contadores_fuera_de_rango(
    value: int,
    code: RejectionCode,
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    document = make_payload()
    document["node"]["boot_counter"] = value
    document["sampling"]["sample_sequence"] = value
    payload = encode(document)
    topic = topic_for()
    max_bytes = 16384
    if code is RejectionCode.PAYLOAD_TOO_LARGE:
        max_bytes = len(payload) - 1
    elif code is RejectionCode.TOPIC_INVALID:
        topic = topic_for(kind="desconocido")
    elif code is RejectionCode.INVALID_JSON:
        payload = payload[:-1] + b', "ext": {"x": NaN}}'
    elif code is RejectionCode.DUPLICATE_KEYS:
        payload = payload[:-1] + b', "schema_version": "1.0"}'

    result = validate(topic, payload, registry, max_bytes=max_bytes)

    assert isinstance(result, Rejected)
    assert result.code is code
    assert result.node_id == result.topic_node_id == document["node"]["id"]
    assert result.boot_counter is None
    assert result.sample_sequence is None


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"time": {"source": "NTP"}}, RejectionCode.TIME_INCONSISTENT),
        ({"schema_version": "2.0"}, RejectionCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"data": {"x": "\x00"}}, RejectionCode.INVALID_JSON),
    ],
)
@pytest.mark.parametrize(("boot_counter", "sample_sequence"), [(-1, -2), (0, -1), (-1, 2**53 - 1)])
def test_rechazo_desde_documento_conserva_solo_contadores_validos(
    overrides: dict[str, Any],
    code: RejectionCode,
    boot_counter: int,
    sample_sequence: int,
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    # Los enteros mayores que 2^53−1 se rechazan antes de revisar versión y tiempo.
    document = make_payload()
    document.update(overrides)
    document["node"]["boot_counter"] = boot_counter
    document["sampling"]["sample_sequence"] = sample_sequence

    result = validate(topic_for(), encode(document), registry)

    assert isinstance(result, Rejected)
    assert result.code is code
    assert result.node_id == result.topic_node_id == document["node"]["id"]
    assert result.boot_counter == (boot_counter if boot_counter >= 0 else None)
    assert result.sample_sequence == (sample_sequence if sample_sequence >= 0 else None)


@pytest.mark.parametrize("method", ["get_node", "get_data_schema"])
def test_excepcion_del_registro_se_propaga(
    method: str,
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    error = ConnectionError("registro no disponible")
    with patch.object(registry, method, side_effect=error), pytest.raises(ConnectionError) as exc:
        validate(topic_for(), encode(make_payload()), registry)

    assert exc.value is error


@pytest.mark.parametrize("stage", ["sobre", "data"])
def test_error_interno_del_analisis_conserva_identidad(
    stage: str,
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    document = make_payload()
    error = RuntimeError("fallo del análisis")
    side_effect = [error] if stage == "sobre" else [None, error]
    with patch.object(validator, "_first_error", side_effect=side_effect):
        result = validate(topic_for(), encode(document), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.ENVELOPE_INVALID
    assert result.node_id == result.topic_node_id == document["node"]["id"]
    assert result.boot_counter == document["node"]["boot_counter"]
    assert result.sample_sequence == document["sampling"]["sample_sequence"]


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        ("node", "boot_counter", 12.0),
        ("sampling", "sample_sequence", 3.0),
        ("device_type", "version", 1.0),
        ("time", "uptime_ms", 3600123.0),
        ("sampling", "period_ms", 1000.0),
        ("delivery", "attempt", 1.0),
    ],
)
def test_entero_del_sobre_rechaza_float(
    section: str,
    field: str,
    value: float,
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    document = make_payload()
    document[section][field] = value

    result = validate(topic_for(), encode(document), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.ENVELOPE_INVALID
    assert result.detail["path"] == f"$.{section}.{field}"


def test_data_conserva_semantica_de_entero_de_json_schema(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    document = make_payload()
    document["data"] = {"samples": 3.0}
    node = registry.get_node(document["node"]["id"])
    assert node is not None
    registry = InMemoryRegistry(
        [node],
        device_schemas={
            (node.device_type_id, node.device_type_version): {
                "type": "object",
                "properties": {"samples": {"type": "integer"}},
            },
        },
    )

    result = validate(topic_for(), encode(document), registry)

    assert isinstance(result, Accepted)
    assert isinstance(result.envelope["data"]["samples"], float)
