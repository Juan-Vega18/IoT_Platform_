"""Invariancia de la huella al orden de las claves (Hypothesis, T2.5)."""

from __future__ import annotations

from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from worker.contract.fingerprint import observation_sha256

_KEY = st.text(min_size=1, max_size=8)
_VALUE = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**6), max_value=10**6),
    st.floats(allow_nan=False, allow_infinity=False, width=64),
)
_PAIRS = st.lists(st.tuples(_KEY, _VALUE), max_size=8, unique_by=lambda pair: pair[0])


def _envelope(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "device_type": {"id": "generic-env", "version": 1},
        "node": {"id": "lab-a-node-001", "boot_counter": 12},
        "sampling": {"sample_sequence": 0},
        "time": {"source": "NONE", "uptime_ms": 0},
        "data": data,
    }


@settings(max_examples=250, deadline=None)
@given(pairs=_PAIRS, nested_pairs=_PAIRS)
def test_permutar_claves_de_data_no_cambia_la_huella(
    pairs: list[tuple[str, Any]], nested_pairs: list[tuple[str, Any]]
) -> None:
    data = {key: value for key, value in pairs}
    nested = {key: value for key, value in nested_pairs}

    # ``nested`` se sobrescribe igual en ambos sobres; sus claves también se
    # permutan para cubrir el orden dentro de objetos anidados.
    izquierda = _envelope({**data, "nested": nested})
    derecha = _envelope(
        {
            **{key: value for key, value in reversed(pairs)},
            "nested": {key: value for key, value in reversed(nested_pairs)},
        }
    )

    assert observation_sha256(izquierda) == observation_sha256(derecha)


@settings(max_examples=200, deadline=None)
@given(pairs=_PAIRS)
def test_la_huella_siempre_son_32_bytes(pairs: list[tuple[str, Any]]) -> None:
    digest = observation_sha256(_envelope({key: value for key, value in pairs}))

    assert len(digest) == 32
