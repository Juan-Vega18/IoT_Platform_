"""Pruebas unitarias del simulador y del informe del banco (sin Docker)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench.report import _oracle, percentiles
from bench.simulator import TIME_SOURCES, NodeConfig, SimulatedNode
from worker.contract.registry import InMemoryRegistry, NodeInfo
from worker.contract.types import Accepted
from worker.contract.validator import validate

TENANT = "bench-unit"
NODE = "bench-unit-n000"


def _node(tmp_path: Path, source: str = "NTP") -> SimulatedNode:
    return SimulatedNode(NodeConfig(NODE, TENANT, "127.0.0.1", 1, 2.0, source,  # type: ignore[arg-type]
                                    tmp_path, clock_offset_s=2.5))


def _registry() -> InMemoryRegistry:
    return InMemoryRegistry([NodeInfo(NODE, TENANT, "generic-env", 1, "active")])


@pytest.mark.parametrize("source", TIME_SOURCES)
@pytest.mark.parametrize("delivery", ["LIVE", "BACKLOG"])
def test_los_mensajes_del_simulador_cumplen_el_contrato(tmp_path, source, delivery):
    node = _node(tmp_path, source)
    node._boot()
    rec = node.take_sample()
    payload = node._payload(rec, delivery, 1)
    result = validate(node.topic, payload, _registry())
    assert isinstance(result, Accepted), result
    envelope = json.loads(payload)
    assert ("device_utc" in envelope["time"]) == (source != "NONE")


def test_boot_counter_se_persiste_y_sube_antes_de_publicar(tmp_path):
    first = _node(tmp_path)
    first._boot()
    assert first.boot_counter == 0
    assert first.take_sample().sample_sequence == 0
    second = _node(tmp_path)
    second._boot()
    assert second.boot_counter == 1
    assert second.take_sample().identity == (NODE, 1, 0)


def test_el_reinicio_conserva_el_backlog_y_reinicia_la_secuencia(tmp_path):
    node = _node(tmp_path)
    node._boot()
    pending = [node.take_sample() for _ in range(3)]
    node.reboot()
    assert node.boot_counter == 1
    assert node.pending_count == 3
    assert node.take_sample().identity == (NODE, 1, 0)
    assert {r.identity for r in pending} <= set(node.records)


def test_reenvio_conserva_la_observacion(tmp_path):
    node = _node(tmp_path, "ESTIMATED")
    node._boot()
    rec = node.take_sample()
    live = json.loads(node._payload(rec, "LIVE", 1))
    backlog = json.loads(node._payload(rec, "BACKLOG", 2))
    live.pop("delivery")
    backlog.pop("delivery")
    assert live == backlog


def test_percentiles_por_rango_mas_cercano():
    stats = percentiles([float(v) for v in range(1, 101)])
    assert (stats["p50"], stats["p95"], stats["p99"], stats["max"]) == (50, 95, 99, 100)
    assert percentiles([])["n"] == 0


def _row(raw_id, seq, classification, temp=20.0, boot=0):
    envelope = {
        "schema_version": "1.0", "message_type": "telemetry",
        "device_type": {"id": "generic-env", "version": 1},
        "node": {"id": NODE, "boot_counter": boot},
        "sampling": {"sample_sequence": seq},
        "time": {"source": "NONE"},
        "delivery": {"type": "LIVE"},
        "data": {"temperature_c": temp},
    }
    return (raw_id, NODE, boot, seq, classification, json.dumps(envelope).encode())


def test_oraculo_de_clasificacion():
    rows = [
        _row(1, 0, "NEW"),
        _row(2, 2, "GAP"),
        _row(3, 1, "OUT_OF_ORDER"),
        _row(4, 1, "DUPLICATED"),
        _row(5, 1, "IDENTITY_CONFLICT", temp=-99.0),
        _row(6, 3, "NEW"),
        _row(7, 1, "GAP", boot=1),
    ]
    counts, mismatches = _oracle(rows)
    assert mismatches == []
    assert counts == {"NEW": 2, "GAP": 2, "OUT_OF_ORDER": 1, "DUPLICATED": 1,
                      "IDENTITY_CONFLICT": 1}
    _, wrong = _oracle([_row(1, 0, "NEW"), _row(2, 0, "NEW")])
    assert wrong == [{"raw_message_id": 2, "identity": [NODE, 0, 0], "expected": "DUPLICATED",
                      "stored": "NEW"}]
