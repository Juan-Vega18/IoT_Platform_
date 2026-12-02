"""Un test por cada ``RejectionCode`` del contrato (T2.3)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from worker.contract.registry import InMemoryRegistry, NodeInfo
from worker.contract.types import NodeStatus, Rejected, RejectionCode
from worker.contract.validator import validate

PAYLOAD_TOO_LARGE = b"x" * 16385


def _registry_for(
    node_id: str = "lab-a-node-001",
    *,
    tenant_id: str = "lab-a",
    status: NodeStatus = "active",
) -> InMemoryRegistry:
    return InMemoryRegistry([NodeInfo(node_id, tenant_id, "generic-env", 1, status)])


def _encode(document: dict[str, Any]) -> bytes:
    return json.dumps(document).encode("utf-8")


def _scenario(
    code: RejectionCode,
    make_payload: Callable[[], dict[str, Any]],
    topic_for: Callable[..., str],
) -> tuple[str, bytes, InMemoryRegistry]:
    payload = make_payload()
    topic = topic_for()
    registry = _registry_for()

    if code is RejectionCode.PAYLOAD_TOO_LARGE:
        return topic, PAYLOAD_TOO_LARGE, registry
    if code is RejectionCode.INVALID_UTF8:
        return topic, b'{"node": {"id": "lab-a-node-001"}, "x": "\xff"}', registry
    if code is RejectionCode.INVALID_JSON:
        return topic, b'{"schema_version": "1.0"', registry
    if code is RejectionCode.DUPLICATE_KEYS:
        return topic, b'{"schema_version": "1.0", "schema_version": "1.0"}', registry
    if code is RejectionCode.ENVELOPE_INVALID:
        payload["campo_desconocido"] = True
        return topic, _encode(payload), registry
    if code is RejectionCode.UNSUPPORTED_SCHEMA_VERSION:
        payload["schema_version"] = "2.0"
        return topic, _encode(payload), registry
    if code is RejectionCode.TOPIC_INVALID:
        return "iot/v2/lab-a/lab-a-node-001/telemetry", _encode(payload), registry
    if code is RejectionCode.TOPIC_NODE_MISMATCH:
        return topic_for(node_id="lab-a-node-002"), _encode(payload), registry
    if code is RejectionCode.TOPIC_TENANT_MISMATCH:
        return topic_for(tenant="lab-b"), _encode(payload), registry
    if code is RejectionCode.UNKNOWN_NODE:
        payload["node"]["id"] = "lab-a-unknown-01"
        return topic_for(node_id="lab-a-unknown-01"), _encode(payload), registry
    if code is RejectionCode.NODE_RETIRED:
        payload["node"]["id"] = "lab-a-node-002"
        return (
            topic_for(node_id="lab-a-node-002"),
            _encode(payload),
            _registry_for("lab-a-node-002", status="retired"),
        )
    if code is RejectionCode.DEVICE_TYPE_MISMATCH:
        payload["device_type"] = {"id": "enose-v2", "version": 1}
        return topic, _encode(payload), registry
    if code is RejectionCode.DATA_SCHEMA_INVALID:
        payload["data"] = {"temperature_c": "muy caliente"}
        return topic, _encode(payload), registry
    if code is RejectionCode.TIME_INCONSISTENT:
        payload["time"] = {"source": "NTP"}
        return topic, _encode(payload), registry

    raise AssertionError(f"falta un escenario para el código {code!r}")


@pytest.mark.parametrize("code", list(RejectionCode), ids=lambda item: item.value)
def test_cada_codigo_de_rechazo_se_produce(
    code: RejectionCode,
    make_payload: Callable[[], dict[str, Any]],
    topic_for: Callable[..., str],
) -> None:
    topic, payload, registry = _scenario(code, make_payload, topic_for)

    result = validate(topic, payload, registry)

    assert isinstance(result, Rejected), result
    assert result.code is code, result.detail
    assert result.detail.get("message")
    assert "error interno del validador" not in result.detail["message"]


def test_los_escenarios_cubren_exactamente_los_codigos() -> None:
    # ``_scenario`` falla para cualquier código nuevo sin escenario; este test
    # deja constancia explícita de la lista para revisarla en el PR.
    assert {code.value for code in RejectionCode} == {
        "PAYLOAD_TOO_LARGE",
        "INVALID_UTF8",
        "INVALID_JSON",
        "DUPLICATE_KEYS",
        "ENVELOPE_INVALID",
        "UNSUPPORTED_SCHEMA_VERSION",
        "TOPIC_INVALID",
        "TOPIC_NODE_MISMATCH",
        "TOPIC_TENANT_MISMATCH",
        "UNKNOWN_NODE",
        "NODE_RETIRED",
        "DEVICE_TYPE_MISMATCH",
        "DATA_SCHEMA_INVALID",
        "TIME_INCONSISTENT",
    }
