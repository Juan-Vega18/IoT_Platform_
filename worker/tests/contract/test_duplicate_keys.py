"""Detección de claves duplicadas en cualquier nivel (ADR-003 §3)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from worker.contract.registry import InMemoryRegistry
from worker.contract.types import Rejected, RejectionCode
from worker.contract.validator import validate


def _text(document: dict[str, Any]) -> str:
    return json.dumps(document)


def _assert_duplicate(
    topic: str,
    payload: bytes,
    registry: InMemoryRegistry,
    expected_path: str,
) -> None:
    result = validate(topic, payload, registry)

    assert isinstance(result, Rejected), result
    assert result.code is RejectionCode.DUPLICATE_KEYS
    assert result.detail["path"] == expected_path
    assert "clave duplicada" in result.detail["message"]


def test_clave_duplicada_en_la_raiz(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    text = _text(make_payload()).replace(
        '"schema_version": "1.0"',
        '"schema_version": "1.0", "schema_version": "1.0"',
        1,
    )

    _assert_duplicate(
        topic_for(), text.encode("utf-8"), registry, "$.schema_version"
    )


def test_clave_duplicada_en_data_anidado(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    payload = make_payload()
    payload["data"] = {"__marcador__": None}
    text = _text(payload).replace(
        '"__marcador__": null',
        '"temperature_c": 21.0, "temperature_c": 22.0',
        1,
    )

    _assert_duplicate(topic_for(), text.encode("utf-8"), registry, "$.data.temperature_c")


def test_clave_duplicada_en_una_lista_de_objetos(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    payload = make_payload()
    payload["data"] = {"__marcador__": []}
    text = _text(payload).replace(
        '"__marcador__": []',
        '"readings": [{"value": 1, "value": 2}]',
        1,
    )

    _assert_duplicate(
        topic_for(), text.encode("utf-8"), registry, "$.data.readings[0].value"
    )
