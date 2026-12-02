"""Mensajes ``status`` y consultas al registro (ADR-003 §8)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from worker.contract.registry import InMemoryRegistry, NodeInfo
from worker.contract.types import Accepted, Rejected, RejectionCode
from worker.contract.validator import validate


def _status_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "message_type": "status",
        "device_type": {"id": "generic-env", "version": 1},
        "node": {"id": "lab-a-node-001", "boot_counter": 12},
        "delivery": {"type": "LIVE"},
        "data": {"online": False, "detalle_libre": [1, 2, 3]},
    }


def test_status_acepta_data_libre_sin_identidad(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = _status_payload()

    result = validate(topic_for(kind="status"), encode(payload), registry)

    assert isinstance(result, Accepted), result
    assert result.message_type == "status"
    assert result.identity is None
    assert result.time_quality is None
    assert result.device_utc_raw is None
    assert result.device_utc is None


def test_message_type_distinto_del_topic_es_envelope_invalido(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = _status_payload()

    result = validate(topic_for(kind="telemetry"), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.ENVELOPE_INVALID


def test_telemetria_valida_su_esquema_de_data(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["data"] = {"temperature_c": -300}

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.DATA_SCHEMA_INVALID
    assert result.detail["path"].startswith("$.data")


def test_tipo_sin_esquema_registrado_es_data_schema_invalid(
    make_payload: Callable[[], dict[str, Any]],
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    registry = InMemoryRegistry(
        [NodeInfo("lab-a-node-001", "lab-a", "tipo-sin-esquema", 1, "active")],
        device_schemas={},
    )
    payload = make_payload()
    payload["device_type"] = {"id": "tipo-sin-esquema", "version": 1}

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.DATA_SCHEMA_INVALID
    assert result.detail["path"] == "$.data"


def test_registro_carga_los_esquemas_incluidos(registry: InMemoryRegistry) -> None:
    assert registry.get_node("lab-a-node-001") is not None
    assert registry.get_node("no-existe") is None
    assert registry.get_data_schema("generic-env", 1) is not None
    assert registry.get_data_schema("generic-env", 2) is None
    assert registry.get_data_schema("enose-v2", 1) is not None
