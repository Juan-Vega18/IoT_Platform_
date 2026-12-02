"""Fixtures de las pruebas del validador del contrato v1 (T2.3)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from worker.contract.registry import InMemoryRegistry, NodeInfo

TENANT_ID = "lab-a"
NODE_ID = "lab-a-node-001"
DEVICE_TYPE_ID = "generic-env"
DEVICE_TYPE_VERSION = 1


def minimal_telemetry() -> dict[str, Any]:
    """Sobre mínimo válido de telemetría para el nodo de ejemplo."""
    return {
        "schema_version": "1.0",
        "message_type": "telemetry",
        "device_type": {"id": DEVICE_TYPE_ID, "version": DEVICE_TYPE_VERSION},
        "node": {"id": NODE_ID, "boot_counter": 12},
        "sampling": {"sample_sequence": 4812},
        "time": {"source": "NONE", "uptime_ms": 3600123},
        "delivery": {"type": "LIVE"},
        "data": {"temperature_c": 21.43},
    }


@pytest.fixture
def make_payload() -> Callable[[], dict[str, Any]]:
    """Devuelve una copia nueva del sobre mínimo válido."""
    return minimal_telemetry


@pytest.fixture
def registry() -> InMemoryRegistry:
    """Registro con un nodo activo, uno retirado y otro de un segundo tenant."""
    return InMemoryRegistry(
        [
            NodeInfo(NODE_ID, TENANT_ID, DEVICE_TYPE_ID, DEVICE_TYPE_VERSION, "active"),
            NodeInfo(
                "lab-a-node-002", TENANT_ID, DEVICE_TYPE_ID, DEVICE_TYPE_VERSION, "retired"
            ),
            NodeInfo("lab-b-node-001", "lab-b", "enose-v2", 1, "active"),
        ]
    )


@pytest.fixture
def encode() -> Callable[[Any], bytes]:
    """Serializa un documento a UTF-8 como lo haría un nodo."""
    return lambda document: json.dumps(document).encode("utf-8")


@pytest.fixture
def topic_for() -> Callable[..., str]:
    """Construye topics ``iot/v1/{tenant}/{node}/{kind}``."""

    def build(
        tenant: str = TENANT_ID, node_id: str = NODE_ID, kind: str = "telemetry"
    ) -> str:
        return f"iot/v1/{tenant}/{node_id}/{kind}"

    return build
