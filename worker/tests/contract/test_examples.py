"""Los ejemplos normativos de ``docs/contracts/v1/examples`` (T2.3)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from worker.contract.registry import InMemoryRegistry
from worker.contract.types import Accepted, Rejected, RejectionCode
from worker.contract.validator import validate

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLES_DIR = REPO_ROOT / "docs" / "contracts" / "v1" / "examples"

VALID_EXAMPLES = sorted(EXAMPLES_DIR.glob("valid-*.json"))
INVALID_EXAMPLES = sorted(EXAMPLES_DIR.glob("invalid-*.json"))

INVALID_CODES: dict[str, RejectionCode] = {
    "invalid-campo-desconocido-en-sobre.json": RejectionCode.ENVELOPE_INVALID,
    "invalid-ntp-sin-tiempo.json": RejectionCode.TIME_INCONSISTENT,
}


@pytest.mark.parametrize("path", VALID_EXAMPLES, ids=lambda item: item.name)
def test_cada_ejemplo_valido_es_aceptado(
    path: Path,
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    topic = topic_for(
        tenant="lab-a",
        node_id=document["node"]["id"],
        kind=document["message_type"],
    )

    result = validate(topic, path.read_bytes(), registry)

    assert isinstance(result, Accepted), result
    assert result.topic.tenant_id == "lab-a"
    assert result.topic.node_id == "lab-a-node-001"
    assert result.message_type == document["message_type"]
    if document["message_type"] == "telemetry":
        assert result.identity is not None
        assert result.identity.node_id == "lab-a-node-001"
        assert result.identity.boot_counter == document["node"]["boot_counter"]
        assert result.identity.sample_sequence == document["sampling"]["sample_sequence"]
    else:
        assert result.identity is None


@pytest.mark.parametrize("path", INVALID_EXAMPLES, ids=lambda item: item.name)
def test_cada_ejemplo_invalido_es_rechazado(
    path: Path,
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    expected = INVALID_CODES[path.name]
    document = json.loads(path.read_text(encoding="utf-8"))
    topic = topic_for(kind=document["message_type"])

    result = validate(topic, path.read_bytes(), registry)

    assert isinstance(result, Rejected), result
    assert result.code is expected
    assert result.detail
    assert "error interno del validador" not in str(result.detail.get("message"))


def test_los_ejemplos_invalidos_estan_mapeados() -> None:
    assert set(INVALID_CODES) == {path.name for path in INVALID_EXAMPLES}
