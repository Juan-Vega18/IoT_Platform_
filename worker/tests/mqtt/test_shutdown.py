"""Regresiones del cierre entre la admisión, el COMMIT y el CONNACK."""

import signal
from contextlib import nullcontext
from threading import Event
from unittest.mock import Mock

import pytest
from paho.mqtt import client as mqtt

from tests.mqtt.test_client import connect, receive
from tests.mqtt.test_client import transport as transport
from worker import app
from worker.mqtt.client import IngestClient


def test_sigterm_entre_desencolar_y_llamar_al_handler(transport, settings_factory, monkeypatch):
    dequeued, release = Event(), Event()
    handler = Mock()
    ingest = IngestClient(settings_factory(), handler)
    persist = ingest._persist_and_ack
    start = ingest.start

    def pause_before_handler(generation, message):
        dequeued.set()
        assert release.wait(3)
        return persist(generation, message)

    def start_and_interrupt():
        start()
        try:
            connect(transport)
            receive(transport, 1)
            assert dequeued.wait(3)
            signal.raise_signal(signal.SIGTERM)
        finally:
            release.set()

    monkeypatch.setattr(ingest, "_persist_and_ack", pause_before_handler)
    monkeypatch.setattr(ingest, "start", start_and_interrupt)
    ingest.run_forever()

    handler.handle.assert_not_called()
    transport.ack.assert_not_called()


@pytest.mark.parametrize("shutdown", ["stop", "run_forever"])
def test_commit_despues_del_plazo_no_confirma(transport, settings_factory, monkeypatch, shutdown):
    entered, release, committed = Event(), Event(), Event()

    def handle(_message):
        entered.set()
        assert release.wait(3)
        committed.set()

    ingest = IngestClient(settings_factory(), Mock(handle=handle))
    start = ingest.start

    def start_with_message():
        start()
        connect(transport)
        receive(transport, 1)
        assert entered.wait(3)

    start_with_message()
    processor = ingest._processor
    assert processor is not None
    try:
        if shutdown == "stop":
            ingest.stop(timeout=0)
        else:
            monkeypatch.setattr(ingest, "start", lambda: signal.raise_signal(signal.SIGTERM))
            monkeypatch.setattr("worker.mqtt.client._SHUTDOWN_TIMEOUT_SECONDS", 0)
            ingest.run_forever()
        assert processor.is_alive()
        assert not committed.is_set()
    finally:
        release.set()
        processor.join(3)

    assert not processor.is_alive()
    assert committed.is_set()
    transport.ack.assert_not_called()


def test_run_sale_con_codigo_0_si_sigterm_coincide_con_connack(
    transport, settings_factory, monkeypatch
):
    settings = settings_factory(
        database_url="postgresql://127.0.0.1/iot_test", mqtt_subscription_mode="shared"
    )
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = ("raw_messages",)
    monkeypatch.setattr(app.psycopg, "connect", Mock(return_value=nullcontext(connection)))
    transport.disconnect.side_effect = lambda: transport.on_loop_exit(mqtt.MQTT_ERR_SUCCESS)

    def loop_start():
        signal.raise_signal(signal.SIGTERM)
        connect(transport, confirm=False)
        return mqtt.MQTT_ERR_SUCCESS

    transport.loop_start.side_effect = loop_start

    assert app.run(settings) == 0
    transport.disconnect.assert_called()
    transport.subscribe.assert_not_called()
