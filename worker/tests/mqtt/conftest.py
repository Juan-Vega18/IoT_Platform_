"""Sesiones, topics y grupos aislados por prueba de MQTT."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from threading import Event
from uuid import uuid4

import pytest
from paho.mqtt import client as mqtt
from pydantic import SecretStr

from worker.config import Settings


@dataclass(frozen=True)
class TestTopics:
    tenant: str
    node: str
    group: str

    @property
    def telemetry(self) -> str:
        return f"iot/v1/{self.tenant}/{self.node}/telemetry"


@pytest.fixture
def topics():
    return TestTopics(f"t-{uuid4().hex}", f"n-{uuid4().hex}", f"g-{uuid4().hex}")


@pytest.fixture
def mqtt_address():
    return os.getenv("IOT_TEST_MQTT_HOST", "127.0.0.1"), int(
        os.getenv("IOT_TEST_MQTT_PORT", "18831")
    )


@pytest.fixture
def settings_factory(topics, mqtt_address):
    def settings(**overrides):
        host, port = mqtt_address
        options = dict(
            mqtt_host=host,
            mqtt_port=port,
            mqtt_tls=False,
            mqtt_protocol=5,
            mqtt_username=None,
            mqtt_password=None,
            mqtt_client_id=f"w-{uuid4().hex}",
            mqtt_shared_group=topics.group,
            mqtt_tenant_filter=topics.tenant,
            mqtt_session_expiry_seconds=300,
            broker_id="mosquitto-pruebas",
            database_url=SecretStr("sqlite-pruebas"),
        )
        return Settings(_env_file=None, **(options | overrides))

    return settings


def unavailable(message: str) -> None:
    if os.getenv("IOT_TEST_REQUIRE_INFRA") == "1":
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture
def publish(mqtt_address, topics):
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id=f"pub-{uuid4().hex}", protocol=mqtt.MQTTv5
    )
    connected = Event()

    def on_connect(_client, _userdata, _flags, reason, _properties):
        if not reason.is_failure:
            connected.set()

    client.on_connect = on_connect
    try:
        client.connect(*mqtt_address)
    except OSError as error:
        unavailable(f"Mosquitto no está disponible en {mqtt_address}: {error}")
    client.loop_start()
    try:
        if not connected.wait(5):
            unavailable(f"Mosquitto no aceptó la conexión en {mqtt_address}")

        def send(count: int) -> None:
            pending = [
                client.publish(
                    topics.telemetry,
                    json.dumps({"node_id": topics.node, "boot_counter": 1, "sample_sequence": i}),
                    qos=1,
                )
                for i in range(count)
            ]
            for item in pending:
                item.wait_for_publish(timeout=5)
                assert item.is_published(), f"Mosquitto no confirmó la publicación {item.mid}"

        yield send
    finally:
        client.disconnect()
        client.loop_stop()
