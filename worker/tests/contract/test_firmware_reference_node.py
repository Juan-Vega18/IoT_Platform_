"""Los mensajes del firmware del nodo de referencia pasan el validador (T2.9 + T2.3).

Compila con g++ el núcleo C++ de ``firmware/reference-node`` (``lib/contract`` y
``test/host/test_contract.cpp``), lo ejecuta para que escriba los mensajes que
genera y los pasa por ``validate``. Así, un cambio en el firmware o en el
validador que rompa el contrato v1 falla aquí. Sin g++ la prueba se omite.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from worker.contract.fingerprint import observation_sha256
from worker.contract.registry import InMemoryRegistry, NodeInfo
from worker.contract.types import Accepted, TimeQuality
from worker.contract.validator import validate

REPO_ROOT = Path(__file__).resolve().parents[3]
FIRMWARE = REPO_ROOT / "firmware" / "reference-node"
TENANT_ID = "lab-a"

# Lo que cada mensaje generado por el firmware debe producir en el validador.
EXPECTED: dict[str, tuple[str, TimeQuality | None, str]] = {
    "telemetry-none-live": ("telemetry", TimeQuality.NO_DEVICE_TIME, "LIVE"),
    "telemetry-ntp-live": ("telemetry", TimeQuality.SYNCED, "LIVE"),
    "telemetry-ntp-backlog": ("telemetry", TimeQuality.SYNCED, "BACKLOG"),
    "telemetry-estimated-backlog": ("telemetry", TimeQuality.UNSYNCED, "BACKLOG"),
    "telemetry-worst-case": ("telemetry", TimeQuality.UNSYNCED, "BACKLOG"),
    "status-lwt": ("status", None, "LIVE"),
    "status-escaped": ("status", None, "LIVE"),
}


@pytest.fixture(scope="module")
def firmware_messages(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ no disponible: no se puede compilar el núcleo del firmware")
    work = tmp_path_factory.mktemp("firmware")
    binary = work / "test_contract"
    sources = sorted((FIRMWARE / "lib" / "contract" / "src").glob("*.cpp"))
    subprocess.run(
        [
            compiler,
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(FIRMWARE / "lib" / "contract" / "src"),
            *map(str, sources),
            str(FIRMWARE / "test" / "host" / "test_contract.cpp"),
            "-o",
            str(binary),
        ],
        check=True,
    )
    out = work / "msgs"
    out.mkdir()
    subprocess.run([str(binary), str(out)], check=True, capture_output=True)
    return {path.stem: path.read_bytes() for path in sorted(out.glob("*.json"))}


def registry_for(messages: dict[str, bytes]) -> InMemoryRegistry:
    """Registra como activos todos los nodos que aparecen en los mensajes."""
    nodes = {}
    for raw in messages.values():
        doc = json.loads(raw)
        node_id = doc["node"]["id"]
        dt = doc["device_type"]
        nodes[node_id] = NodeInfo(node_id, TENANT_ID, dt["id"], dt["version"], "active")
    return InMemoryRegistry(list(nodes.values()))


def test_el_firmware_genera_todos_los_mensajes_esperados(
    firmware_messages: dict[str, bytes],
) -> None:
    assert set(firmware_messages) == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_cada_mensaje_del_firmware_es_aceptado(
    name: str, firmware_messages: dict[str, bytes]
) -> None:
    raw = firmware_messages[name]
    doc = json.loads(raw)
    kind, quality, delivery = EXPECTED[name]
    topic = f"iot/v1/{TENANT_ID}/{doc['node']['id']}/{kind}"

    result = validate(topic, raw, registry_for(firmware_messages))

    assert isinstance(result, Accepted), result
    assert result.message_type == kind
    assert result.time_quality == quality
    assert result.delivery_type == delivery
    if kind == "telemetry":
        assert result.identity is not None
        assert result.identity.boot_counter == doc["node"]["boot_counter"]
        assert result.identity.sample_sequence == doc["sampling"]["sample_sequence"]


def test_el_reenvio_del_firmware_es_la_misma_observacion(
    firmware_messages: dict[str, bytes],
) -> None:
    """ADR-003 §5.3/§6: LIVE y su reenvío BACKLOG tienen la misma huella (DUPLICATED)."""
    live = json.loads(firmware_messages["telemetry-ntp-live"])
    again = json.loads(firmware_messages["telemetry-ntp-backlog"])
    assert live["delivery"] != again["delivery"]
    assert observation_sha256(live) == observation_sha256(again)
