"""Pruebas de entrega y confirmación con Mosquitto real."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Event, Lock

import pytest
from paho.mqtt import client as mqtt

from tests.mqtt.support import SqliteHandler, on_subscribed, wait_for
from worker.mqtt.client import IngestClient

pytestmark = pytest.mark.integration


@contextmanager
def running(ingest: IngestClient):
    ready = Event()
    on_subscribed(ingest, ready.set)
    ingest.start()
    try:
        assert ready.wait(5), "Mosquitto no confirmó ambas suscripciones con QoS 1"
        yield
    finally:
        ingest.stop(5)


@contextmanager
def replica(settings, database, ready, *, delay):
    with subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tests.mqtt.subprocess_worker",
            str(database),
            str(ready),
            str(delay),
        ],
        cwd=Path(__file__).resolve().parents[2],
        stdin=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdin is not None
            with process.stdin:
                process.stdin.write(settings.model_dump_json())
            wait_for(lambda: ready.exists() or process.poll() is not None, "SUBACK del subproceso")
            assert process.poll() is None
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    assert process.wait(timeout=5) == 0
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise


def assert_all(handler: SqliteHandler, node: str, count: int) -> None:
    wait_for(lambda: handler.count() >= count, f"{count} identidades guardadas")
    assert handler.identities() == {(node, 1, i) for i in range(count)}


def test_worker_sigkill(publish, settings_factory, topics, tmp_path):
    settings = settings_factory()
    handler = SqliteHandler(tmp_path / "ingesta.db")
    with replica(settings, handler.path, tmp_path / "primero", delay=0.004) as process:
        publish(1000)
        wait_for(lambda: handler.count() >= 100, "100 COMMIT antes de SIGKILL")
        process.kill()
        assert process.wait(timeout=5) == -signal.SIGKILL
        assert 100 <= handler.count() <= 900

    with replica(settings, handler.path, tmp_path / "segundo", delay=0):
        assert_all(handler, topics.node, 1000)
        assert handler.receptions()[settings.mqtt_client_id] >= 1000


def test_database_outage(publish, settings_factory, topics, tmp_path, monkeypatch):
    handler = SqliteHandler(tmp_path / "ingesta.db")
    handler.down.set()
    sessions: list[bool] = []

    class Events:
        def connection_event(self, event_type, _reason_code, details):
            if event_type == "WORKER_CONNECTED":
                sessions.append(details["session_present"])

    ingest = IngestClient(settings_factory(), handler, Events(), backoff_initial=0.1, backoff_max=1)
    ack = ingest._client.ack
    acknowledged: list[tuple[int, bool]] = []

    def record_ack(mid, qos):
        acknowledged.append((mid, handler.down.is_set()))
        return ack(mid, qos)

    monkeypatch.setattr(ingest._client, "ack", record_ack)
    with running(ingest):
        deadline = time.monotonic() + float(os.getenv("IOT_TEST_OUTAGE_SECONDS", "10"))
        publish(200)
        assert handler.failed.wait(5), "El handler nunca recibió mensajes durante el corte"
        time.sleep(max(0, deadline - time.monotonic()))
        assert acknowledged == []
        assert handler.count() == 0
        handler.down.clear()
        assert_all(handler, topics.node, 200)
        wait_for(lambda: len(acknowledged) >= 200, "200 PUBACK después del corte")
    assert all(not during_outage for _, during_outage in acknowledged)
    assert sessions[0] is False and any(sessions[1:])


def test_shared_subscription(publish, settings_factory, topics, tmp_path, monkeypatch):
    handler = SqliteHandler(tmp_path / "ingesta.db")
    settings = [settings_factory(mqtt_subscription_mode="shared") for _ in range(2)]
    replicas = [IngestClient(item, handler) for item in settings]
    activity = Lock()
    last_delivery = time.monotonic()
    deliveries = acknowledgements = 0

    def track_activity(ingest):
        on_message = ingest._client.on_message
        ack = ingest._client.ack

        def record_message(client, userdata, message):
            nonlocal deliveries, last_delivery
            with activity:
                deliveries += 1
                last_delivery = time.monotonic()
            on_message(client, userdata, message)

        def record_ack(mid, qos):
            nonlocal acknowledgements
            result = ack(mid, qos)
            if result == mqtt.MQTT_ERR_SUCCESS:
                with activity:
                    acknowledgements += 1
            return result

        monkeypatch.setattr(ingest._client, "on_message", record_message)
        monkeypatch.setattr(ingest._client, "ack", record_ack)

    def drained_and_quiet():
        with activity:
            return (
                time.monotonic() - last_delivery >= 2
                and deliveries == acknowledgements
                and all(ingest._queue.empty() for ingest in replicas)
            )

    with ExitStack() as active:
        for ingest in replicas:
            track_activity(ingest)
            active.enter_context(running(ingest))
        publish(500)
        assert_all(handler, topics.node, 500)
        wait_for(drained_and_quiet, "colas vacías y dos segundos sin entregas")

    receptions = handler.receptions()
    assert set(receptions) == {item.mqtt_client_id for item in settings}
    assert sum(receptions.values()) == 500


def test_network_loss_resumes_session(publish, settings_factory, topics, tmp_path):
    handler = SqliteHandler(tmp_path / "ingesta.db")
    entered, release, reconnected = Event(), Event(), Event()

    class PausedHandler:
        def handle(self, message):
            entered.set()
            assert release.wait(5)
            handler.handle(message)

    class Events:
        def connection_event(self, event_type, _reason_code, details):
            if event_type == "WORKER_CONNECTED" and details["session_present"]:
                reconnected.set()

    ingest = IngestClient(settings_factory(), PausedHandler(), Events())
    with running(ingest):
        try:
            publish(30)
            assert entered.wait(5)
            connection = ingest._client.socket()
            assert connection is not None
            connection.shutdown(socket.SHUT_RDWR)
            assert reconnected.wait(5), "Paho no reanudó la sesión tras el corte de red"
        finally:
            release.set()
        assert_all(handler, topics.node, 30)


@pytest.mark.parametrize("protocol", [5, 311])
def test_ack_order_and_commit(publish, settings_factory, topics, tmp_path, monkeypatch, protocol):
    handler = SqliteHandler(tmp_path / "ingesta.db")
    ingest = IngestClient(settings_factory(mqtt_protocol=protocol), handler)
    on_message = ingest._client.on_message
    ack = ingest._client.ack
    received: list[int] = []
    acknowledged: list[int] = []
    committed_at_ack: list[int] = []

    def record_message(client, userdata, message):
        received.append(message.mid)
        on_message(client, userdata, message)

    def record_ack(mid, qos):
        committed_at_ack.append(handler.count())
        acknowledged.append(mid)
        return ack(mid, qos)

    monkeypatch.setattr(ingest._client, "on_message", record_message)
    monkeypatch.setattr(ingest._client, "ack", record_ack)
    with running(ingest):
        publish(300)
        assert_all(handler, topics.node, 300)
        wait_for(lambda: len(acknowledged) >= 300, "300 PUBACK")

    assert len(received) == 300
    assert acknowledged == received
    assert committed_at_ack == list(range(1, 301))
