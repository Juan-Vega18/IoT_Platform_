"""Los rechazos conservan la identidad legible para auditoría (ADR-004 §2)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from worker.contract.registry import InMemoryRegistry
from worker.contract.types import Rejected, RejectionCode
from worker.contract.validator import validate


def test_rechazo_conserva_identidad_completa(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["node"]["boot_counter"] = 77
    payload["sampling"]["sample_sequence"] = 900
    payload["campo_desconocido"] = "sobra"

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.ENVELOPE_INVALID
    assert result.node_id == "lab-a-node-001"
    assert result.boot_counter == 77
    assert result.sample_sequence == 900
    assert result.topic_node_id == "lab-a-node-001"


def test_rechazo_ignora_tipos_raros_pero_conserva_el_resto(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["node"]["boot_counter"] = True
    payload["sampling"]["sample_sequence"] = "900"
    payload["campo_desconocido"] = "sobra"

    result = validate(topic_for(), encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.node_id == "lab-a-node-001"
    assert result.boot_counter is None
    assert result.sample_sequence is None


def test_topic_invalido_aun_lee_la_identidad_del_payload(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    encode: Callable[[Any], bytes],
) -> None:
    payload = make_payload()
    payload["node"]["boot_counter"] = 5
    payload["sampling"]["sample_sequence"] = 42

    result = validate("no-es-un-topic", encode(payload), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.TOPIC_INVALID
    assert result.topic_node_id is None
    assert result.node_id == "lab-a-node-001"
    assert result.boot_counter == 5
    assert result.sample_sequence == 42


def test_topic_node_mismatch_conserva_ambos_nodos(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    result = validate(topic_for(node_id="lab-a-node-002"), encode(make_payload()), registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.TOPIC_NODE_MISMATCH
    assert result.topic_node_id == "lab-a-node-002"
    assert result.node_id == "lab-a-node-001"
    assert result.boot_counter == 12
    assert result.sample_sequence == 4812
