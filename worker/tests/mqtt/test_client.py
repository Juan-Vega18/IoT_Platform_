"""Pruebas de la frontera entre sesión MQTT y persistencia sin broker."""

from __future__ import annotations

import logging
from struct import error as StructError
from threading import Event
from unittest.mock import Mock

import pytest
from paho.mqtt import client as mqtt
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from tests.mqtt.support import wait_for
from worker.mqtt.client import IngestClient


@pytest.fixture
def transport(monkeypatch):
    client = Mock(spec=mqtt.Client)
    client.loop_start.return_value = mqtt.MQTT_ERR_SUCCESS
    client.subscribe.return_value = (mqtt.MQTT_ERR_SUCCESS, 1)
    client.ack.return_value = mqtt.MQTT_ERR_SUCCESS
    client.socket.return_value = None
    monkeypatch.setattr("worker.mqtt.client._NetworkClient", Mock(return_value=client))
    return client


@pytest.fixture
def mqtt_log(caplog, monkeypatch):
    # La configuración de logging de Alembic deshabilita los loggers existentes.
    monkeypatch.setattr(logging.getLogger("worker.mqtt.client"), "disabled", False)
    return caplog


def connect(transport, *, session_present=False, confirm=True):
    transport.on_connect(
        transport, None, mqtt.ConnectFlags(session_present), ReasonCode(PacketTypes.CONNACK), None
    )
    if confirm:
        suback(transport, 1, 1)


def suback(transport, *codes, mid=1):
    reasons = [ReasonCode(PacketTypes.SUBACK, identifier=code) for code in codes]
    transport.on_subscribe(transport, None, mid, reasons, None)


def receive(transport, mid, payload=b"original"):
    message = mqtt.MQTTMessage(mid, b"iot/v1/tenant/node/telemetry")
    message.payload = payload
    message.qos = 1
    transport.on_message(transport, None, message)


def test_resumed_session_waits_for_matching_suback(transport, settings_factory):
    handler, events = Mock(), Mock()
    ingest = IngestClient(settings_factory(), handler, events)
    ingest.start()
    try:
        connect(transport, session_present=True, confirm=False)
        receive(transport, 7)
        suback(transport, 1, 1, mid=2)
        events.connection_event.assert_not_called()
        assert ingest._queue.empty()
        handler.handle.assert_not_called()
        transport.ack.assert_not_called()

        suback(transport, 1, 1)
        receive(transport, 8)
        wait_for(lambda: transport.ack.call_count == 2, "PUBACK de la sesión reanudada")
    finally:
        ingest.stop()

    events.connection_event.assert_called_once_with(
        "WORKER_CONNECTED", "Success", {"session_present": True}
    )
    assert [call.args[0].mid for call in handler.handle.call_args_list] == [7, 8]
    assert [call.args for call in transport.ack.call_args_list] == [(7, 1), (8, 1)]


@pytest.mark.parametrize("codes", [(128, 0), (1, 0), (128, 1), (1, 2), (1,)])
def test_bad_suback_disconnects_and_retries(transport, settings_factory, mqtt_log, codes):
    handler, events = Mock(), Mock()
    ingest = IngestClient(settings_factory(), handler, events, backoff_initial=0.01)
    ingest.start()
    try:
        connect(transport, confirm=False)
        receive(transport, 7)
        suback(transport, *codes)

        transport.disconnect.assert_called_once()
        events.connection_event.assert_called_once_with(
            "WORKER_DISCONNECTED", "SUBACK_QOS_1_REQUIRED", {"reason_codes": list(codes)}
        )
        assert "Fallaron las suscripciones MQTT con QoS 1" in mqtt_log.text
        wait_for(lambda: transport.loop_start.call_count == 2, "reconexión tras SUBACK inválido")
        handler.handle.assert_not_called()
        transport.ack.assert_not_called()

        connect(transport, session_present=True)
        receive(transport, 8)
        wait_for(lambda: transport.ack.called, "PUBACK tras restablecer las suscripciones")
    finally:
        ingest.stop()

    assert handler.handle.call_count == 1
    transport.ack.assert_called_once_with(8, 1)
    assert events.connection_event.call_args.args == (
        "WORKER_CONNECTED", "Success", {"session_present": True}
    )


@pytest.mark.parametrize("method", ["connect_async", "loop_start"])
def test_start_propagates_setup_error(transport, settings_factory, mqtt_log, method):
    getattr(transport, method).side_effect = RuntimeError("Fallo simulado")
    ingest = IngestClient(settings_factory(), Mock())
    try:
        with pytest.raises(RuntimeError, match="Fallo simulado"):
            ingest.start()
    finally:
        ingest.stop()
    assert "Falló el bucle MQTT (RuntimeError)" in mqtt_log.text


def test_run_forever_propagates_network_thread_failure(monkeypatch, settings_factory, mqtt_log):
    def fail(*_args, **_kwargs):
        raise StructError("Fallo simulado en CONNECT")

    monkeypatch.setattr(mqtt.Client, "reconnect", fail)
    ingest = IngestClient(settings_factory(), Mock())
    with pytest.raises(RuntimeError, match=r"Falló el bucle MQTT \(error\)"):
        ingest.run_forever()
    assert "Falló el bucle MQTT (error)" in mqtt_log.text


def test_handler_failure_discards_generation_without_ack(transport, settings_factory, mqtt_log):
    entered, release, disconnected = Event(), Event(), Event()

    def fail(_message):
        entered.set()
        assert release.wait(5)
        raise RuntimeError("dato-privado")

    handler = Mock()
    handler.handle.side_effect = fail
    transport.disconnect.side_effect = disconnected.set
    ingest = IngestClient(settings_factory(), handler, backoff_initial=10)
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1, b"dato-privado")
        assert entered.wait(5)
        receive(transport, 2)
        receive(transport, 3)
        release.set()
        assert disconnected.wait(5)
        receive(transport, 4)
    finally:
        release.set()
        ingest.stop(5)

    assert handler.handle.call_count == 1
    transport.ack.assert_not_called()
    assert "No se pudo guardar el mensaje MQTT" in mqtt_log.text
    assert "dato-privado" not in mqtt_log.text


def test_late_commit_cannot_ack_reused_mid(transport, settings_factory):
    entered, release = Event(), Event()
    committed: list[bytes] = []

    def handle(message):
        if message.payload == b"anterior":
            entered.set()
            assert release.wait(5)
        committed.append(message.payload)

    commits_at_ack: list[list[bytes]] = []

    def ack(_mid, _qos):
        commits_at_ack.append(committed.copy())
        return mqtt.MQTT_ERR_SUCCESS

    transport.ack.side_effect = ack
    ingest = IngestClient(settings_factory(), Mock(handle=handle))
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1, b"anterior")
        assert entered.wait(5)
        receive(transport, 2, b"pendiente")
        transport.on_socket_close(transport, None, object())
        connect(transport, session_present=True)
        receive(transport, 1, b"actual")
        release.set()
        wait_for(lambda: bool(commits_at_ack), "PUBACK de la nueva generación")
    finally:
        release.set()
        ingest.stop(5)

    transport.ack.assert_called_once_with(1, 1)
    assert commits_at_ack == [[b"anterior", b"actual"]]


def test_stop_leaves_pending_messages_unacknowledged(transport, settings_factory):
    entered, release = Event(), Event()

    def handle(_message):
        entered.set()
        assert release.wait(5)

    handler = Mock(handle=Mock(side_effect=handle))
    ingest = IngestClient(settings_factory(), handler)
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1)
        assert entered.wait(5)
        receive(transport, 2)
        ingest.stop(0)
        transport.disconnect.assert_called_once()
    finally:
        release.set()
        ingest.stop(5)

    assert handler.handle.call_count == 1
    transport.ack.assert_not_called()
