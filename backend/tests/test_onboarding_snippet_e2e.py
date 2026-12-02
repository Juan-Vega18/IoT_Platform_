"""El fragmento de Python del kit publica mensajes que el worker acepta (Mosquitto real).

Ejecuta el fragmento generado dos veces (dos arranques) contra un Mosquitto local y pasa
cada mensaje por el validador del worker: boot_counter persistido y creciente,
sample_sequence desde 0, QoS 1 y contrato v1.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.onboarding.kit import PASSWORD_PLACEHOLDER, build_kit
from app.onboarding.schemas import BrokerInfo

paho = pytest.importorskip("paho.mqtt.client")
registry_mod = pytest.importorskip("worker.contract.registry")
validator_mod = pytest.importorskip("worker.contract.validator")

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["temperature_c"],
    "properties": {
        "temperature_c": {"type": ["number", "null"], "minimum": -273.15},
        "sensor_status": {"enum": ["OK", "READ_ERROR"]},
    },
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def broker(tmp_path: Path) -> Iterator[int]:
    binary = shutil.which("mosquitto") or "/usr/sbin/mosquitto"
    if not Path(binary).exists():
        pytest.skip("mosquitto no está instalado")
    port = _free_port()
    conf = tmp_path / "m.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
    proc = subprocess.Popen([binary, "-c", str(conf)], stderr=subprocess.DEVNULL)  # noqa: S603
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield port
    proc.terminate()
    proc.wait(5)


def test_fragmento_python_cumple_el_contrato(broker: int, tmp_path: Path) -> None:
    kit = build_kit(
        tenant_id="lab-e2e",
        node_id="nodo-e2e-01",
        initial_boot_counter=4,
        device_type_id="generic-env",
        device_type_version=1,
        data_schema=SCHEMA,
        broker=BrokerInfo(host="127.0.0.1", port=broker, tls=False),
        profile={"sampling": {"period_ms": 200, "clock_source": "NTP"}},
    )
    snippet = next(s for s in kit.snippets if s.id == "python-linux")
    script = tmp_path / snippet.filename
    script.write_text(snippet.code.replace(PASSWORD_PLACEHOLDER, "x"))

    received: list[tuple[str, bytes]] = []
    ready = threading.Event()
    sub = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id="e2e-sub")
    sub.on_connect = lambda c, *a: (c.subscribe("iot/v1/#", qos=1), ready.set())
    sub.on_message = lambda c, u, m: received.append((m.topic, m.payload))
    sub.connect("127.0.0.1", broker)
    sub.loop_start()
    assert ready.wait(5)
    time.sleep(0.3)

    env = {"IOT_MAX_SAMPLES": "3", "IOT_STATE_DIR": str(tmp_path / "estado"), "PATH": "/usr/bin"}
    for _ in range(2):  # dos arranques
        subprocess.run([sys.executable, str(script)], env=env, check=True, timeout=60)  # noqa: S603
    deadline = time.time() + 5
    while len(received) < 6 and time.time() < deadline:
        time.sleep(0.1)
    sub.loop_stop()

    node = registry_mod.NodeInfo(
        node_id="nodo-e2e-01",
        tenant_id="lab-e2e",
        device_type_id="generic-env",
        device_type_version=1,
        status="active",
    )
    registry = registry_mod.InMemoryRegistry([node], device_schemas={("generic-env", 1): SCHEMA})
    identities: list[tuple[int, int]] = []
    for topic, payload in received:
        assert topic == kit.topic
        result: Any = validator_mod.validate(topic, payload, registry)
        assert hasattr(result, "envelope"), result
        identities.append((result.identity.boot_counter, result.identity.sample_sequence))
        assert json.loads(payload)["time"]["source"] in {"NTP", "NONE"}
    assert identities == [(4, 0), (4, 1), (4, 2), (5, 0), (5, 1), (5, 2)]
