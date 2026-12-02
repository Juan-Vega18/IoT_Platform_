"""Las copias empaquetadas deben ser idénticas a docs/contracts/v1 (T2.3)."""

from __future__ import annotations

from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCS_V1 = REPO_ROOT / "docs" / "contracts" / "v1"
DEVICE_TYPES_DIR = DOCS_V1 / "device-types"

DOCUMENTOS = [
    "envelope.schema.json",
    *[
        f"device-types/{path.name}"
        for path in sorted(DEVICE_TYPES_DIR.glob("*.schema.json"), key=lambda item: item.name)
    ],
]


def _copias() -> Traversable:
    return resources.files("worker.contract").joinpath("schemas")


@pytest.mark.parametrize("relative", DOCUMENTOS)
def test_copia_byte_a_byte(relative: str) -> None:
    original = (DOCS_V1 / relative).read_bytes()
    copia = _copias().joinpath(relative).read_bytes()

    assert copia == original


def test_no_faltan_esquemas_de_dispositivo() -> None:
    copias = _copias().joinpath("device-types")
    nombres_docs = {path.name for path in DEVICE_TYPES_DIR.glob("*.schema.json")}
    nombres_copias = {
        entry.name for entry in copias.iterdir() if entry.name.endswith(".schema.json")
    }

    assert nombres_copias == nombres_docs
