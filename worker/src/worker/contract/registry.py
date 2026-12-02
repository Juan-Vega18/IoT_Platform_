"""Registro de nodos y esquemas de dispositivo que consulta el validador.

``Registry`` es el puerto que implementará la base de datos (ADR-004);
``InMemoryRegistry`` sirve para tests y para cargar los esquemas incluidos.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from worker.contract.schemas import bundled_device_type_schemas
from worker.contract.types import NodeStatus


@dataclass(frozen=True, slots=True)
class NodeInfo:
    """Fila de ``nodes`` necesaria para validar un mensaje (ADR-004 §2)."""

    node_id: str
    tenant_id: str
    device_type_id: str
    device_type_version: int
    status: NodeStatus


class Registry(Protocol):
    """Puerto de solo lectura hacia el catálogo de nodos y tipos."""

    def get_node(self, node_id: str) -> NodeInfo | None:
        """Devuelve el nodo registrado o ``None`` si no existe."""
        ...

    def get_data_schema(
        self, device_type_id: str, version: int
    ) -> Mapping[str, Any] | None:
        """Devuelve el JSON Schema de ``data`` o ``None`` si no está registrado."""
        ...


class InMemoryRegistry:
    """Registro en memoria para tests, con los esquemas incluidos por defecto."""

    def __init__(
        self,
        nodes: Iterable[NodeInfo] = (),
        *,
        device_schemas: Mapping[tuple[str, int], Mapping[str, Any]] | None = None,
    ) -> None:
        self._nodes: dict[str, NodeInfo] = {node.node_id: node for node in nodes}
        if device_schemas is None:
            self._device_schemas: dict[tuple[str, int], Mapping[str, Any]] = dict(
                bundled_device_type_schemas()
            )
        else:
            self._device_schemas = dict(device_schemas)

    def get_node(self, node_id: str) -> NodeInfo | None:
        return self._nodes.get(node_id)

    def get_data_schema(
        self, device_type_id: str, version: int
    ) -> Mapping[str, Any] | None:
        return self._device_schemas.get((device_type_id, version))
