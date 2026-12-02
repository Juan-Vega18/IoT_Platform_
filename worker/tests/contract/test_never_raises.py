"""Propiedades: ``validate`` nunca lanza con entradas arbitrarias (T2.3)."""

from __future__ import annotations

import json
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from worker.contract.registry import InMemoryRegistry, NodeInfo
from worker.contract.types import Accepted, Rejected
from worker.contract.validator import validate

MAX_EXAMPLES = 500
TOPIC = "iot/v1/lab-a/lab-a-node-001/telemetry"

# Registro de solo lectura compartido por los ejemplos generados.
REGISTRY = InMemoryRegistry(
    [NodeInfo("lab-a-node-001", "lab-a", "generic-env", 1, "active")]
)

_SCALARS = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=20)
)
_JSON_VALUES = st.recursive(
    _SCALARS,
    lambda children: st.lists(children, max_size=5)
    | st.dictionaries(st.text(max_size=20), children, max_size=5),
    max_leaves=15,
)


@settings(max_examples=MAX_EXAMPLES, deadline=None)
@given(payload=st.binary(max_size=20000))
def test_payloads_binarios_aleatorios(payload: bytes) -> None:
    result = validate(TOPIC, payload, REGISTRY)

    assert isinstance(result, (Accepted, Rejected))


@settings(max_examples=MAX_EXAMPLES, deadline=None)
@given(document=_JSON_VALUES, topic=st.text(max_size=120))
def test_json_aleatorio_y_topics_aleatorios(document: Any, topic: str) -> None:
    payload = json.dumps(document).encode("utf-8")

    result = validate(topic, payload, REGISTRY)

    assert isinstance(result, (Accepted, Rejected))
