"""ADR-009: lotes con ACK tras el COMMIT y en orden; sesión tomada por otra réplica."""

from __future__ import annotations

from threading import Event
from unittest.mock import Mock

from paho.mqtt import client as mqtt
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from tests.mqtt.support import wait_for
from tests.mqtt.test_client import connect, receive, transport  # noqa: F401
from worker.mqtt.client import IngestClient


class BatchHandler:
    def __init__(self, mqtt_transport, fail_on: int | None = None) -> None:
        self.transport = mqtt_transport
        self.batches: list[list[int]] = []
        self.entered, self.release = Event(), Event()
        self.fail_on = fail_on
        self.acks_seen: list[int] = []

    def handle(self, message) -> None:
        self.handle_batch([message])

    def handle_batch(self, messages) -> None:
        # Ningún ACK puede salir antes de que el lote quede guardado.
        self.acks_seen.append(self.transport.ack.call_count)
        self.batches.append([m.mid for m in messages])
        if len(self.batches) == 1:
            self.entered.set()
            assert self.release.wait(3)
        if self.fail_on is not None and self.fail_on in self.batches[-1]:
            raise RuntimeError("fallo simulado")


def test_lote_confirma_en_orden_tras_guardar(transport, settings_factory):  # noqa: F811
    handler = BatchHandler(transport)
    ingest = IngestClient(settings_factory(), handler, batch_max=10)
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1)
        assert handler.entered.wait(3)
        for mid in (2, 3, 4):
            receive(transport, mid)
        handler.release.set()
        wait_for(lambda: transport.ack.call_count == 4, "4 PUBACK")
    finally:
        ingest.stop()
    assert handler.batches == [[1], [2, 3, 4]]
    assert handler.acks_seen == [0, 1]
    assert [call.args for call in transport.ack.call_args_list] == [(1, 1), (2, 1), (3, 1), (4, 1)]


def test_lote_fallido_no_confirma_ninguno(transport, settings_factory):  # noqa: F811
    handler = BatchHandler(transport, fail_on=3)
    ingest = IngestClient(settings_factory(), handler, batch_max=10, backoff_initial=0.01)
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1)
        assert handler.entered.wait(3)
        for mid in (2, 3, 4):
            receive(transport, mid)
        handler.release.set()
        wait_for(lambda: transport.loop_start.call_count == 2, "reconexión tras el fallo")
    finally:
        ingest.stop()
    assert [call.args for call in transport.ack.call_args_list] == [(1, 1)]


def test_tramo_fallido_conserva_solo_los_ack_de_los_commits_previos(
    transport, settings_factory,  # noqa: F811
):
    handler = BatchHandler(transport, fail_on=6)
    ingest = IngestClient(
        settings_factory(ingest_ack_chunk=3), handler, batch_max=10, backoff_initial=0.01,
    )
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1)
        assert handler.entered.wait(3)
        for mid in range(2, 9):
            receive(transport, mid)
        handler.release.set()
        wait_for(lambda: transport.loop_start.call_count == 2, "reconexión tras el tramo fallido")
    finally:
        ingest.stop()
    assert handler.batches == [[1], [2, 3, 4], [5, 6, 7]]
    assert handler.acks_seen == [0, 1, 4]
    assert [call.args for call in transport.ack.call_args_list] == [(mid, 1) for mid in range(1, 5)]


def test_lote_maximo(transport, settings_factory):  # noqa: F811
    handler = BatchHandler(transport)
    ingest = IngestClient(settings_factory(), handler, batch_max=2)
    ingest.start()
    try:
        connect(transport)
        receive(transport, 1)
        assert handler.entered.wait(3)
        for mid in (2, 3, 4, 5):
            receive(transport, mid)
        handler.release.set()
        wait_for(lambda: transport.ack.call_count == 5, "5 PUBACK")
    finally:
        ingest.stop()
    assert handler.batches == [[1], [2, 3], [4, 5]]


def test_sesion_tomada_detiene_la_ingesta(transport, settings_factory):  # noqa: F811
    ingest = IngestClient(settings_factory(), Mock())
    ingest.start()
    try:
        connect(transport)
        transport.on_disconnect(
            transport, None, mqtt.DisconnectFlags(True),
            ReasonCode(PacketTypes.DISCONNECT, identifier=142), None,
        )
        wait_for(lambda: ingest._stopping.is_set(), "parada por sesión tomada")
        assert "SESSION_TAKEN_OVER" in str(ingest._network_error)
    finally:
        ingest.stop()
