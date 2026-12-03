"""Conversión E-NOSE → contrato v1: identidad intacta, nada inventado, nada personal.

cd worker && .venv/bin/python -m pytest ../importadores/enose/tests -q
"""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from enose_legado.convertir import (
    DEVICE_TYPE_ID,
    DEVICE_TYPE_VERSION,
    ConversionError,
    convertir,
    lecturas,
)
from enose_legado.redaccion import Seudonimizador, contiene_dato_sensible

from worker.contract.fingerprint import observation_sha256
from worker.contract.registry import InMemoryRegistry, NodeInfo
from worker.contract.types import Accepted, TimeQuality
from worker.contract.validator import validate

RAIZ = Path(__file__).resolve().parents[1]
MUESTRA = RAIZ / "muestra" / "enose-muestra.jsonl.gz"
MANIFIESTO = RAIZ / "muestra" / "MANIFIESTO.json"
REPO = RAIZ.parents[1]


def _filas() -> list[dict[str, Any]]:
    with gzip.open(MUESTRA, "rt", encoding="utf-8") as f:
        return [json.loads(linea) for linea in f]


@pytest.fixture(scope="module")
def filas() -> list[dict[str, Any]]:
    return _filas()


@pytest.fixture(scope="module")
def registro() -> InMemoryRegistry:
    return InMemoryRegistry(
        NodeInfo(f"node-00{i}", "enose-fase2", DEVICE_TYPE_ID, DEVICE_TYPE_VERSION, "active")
        for i in range(1, 6)
    )


def test_manifiesto_coincide_con_la_muestra(filas: list[dict[str, Any]]) -> None:
    manifiesto = json.loads(MANIFIESTO.read_text(encoding="utf-8"))
    assert manifiesto["sha256"] == hashlib.sha256(MUESTRA.read_bytes()).hexdigest()
    assert manifiesto["recepciones"] == len(filas)


def test_muestra_sin_datos_personales_ni_secretos() -> None:
    texto = gzip.decompress(MUESTRA.read_bytes()).decode("utf-8")
    for prohibido in ("192.168.", "JUAN", "telegram", "bot_token", "password"):
        assert prohibido.lower() not in texto.lower()
    for fila in map(json.loads, texto.splitlines()):
        assert not contiene_dato_sensible(fila["payload"])


def test_todas_las_recepciones_cumplen_el_contrato(
    filas: list[dict[str, Any]], registro: InMemoryRegistry
) -> None:
    calidades = set()
    for fila in filas:
        m = convertir(fila)
        resultado = validate(m.topic, m.payload, registro)
        assert isinstance(resultado, Accepted), (fila["legacy_id"], resultado)
        calidades.add(resultado.time_quality)
        assert len(m.payload) < 16384
    assert calidades == {TimeQuality.SYNCED, TimeQuality.NO_DEVICE_TIME}


def test_identidad_y_tiempos_se_conservan(filas: list[dict[str, Any]]) -> None:
    for fila in filas:
        m = convertir(fila)
        v1 = json.loads(m.payload)
        original = fila["payload"]
        assert (
            v1["node"]["id"],
            v1["node"]["boot_counter"],
            v1["sampling"]["sample_sequence"],
        ) == (fila["node_id"], fila["boot_counter"], fila["sample_sequence"])
        assert m.topic == f"iot/v1/enose-fase2/{fila['node_id']}/telemetry"
        assert m.server_received_at.isoformat() == fila["server_received_at"]
        marca = original["time"]["timestamp_utc"]
        if marca:
            assert v1["time"] == {**v1["time"], "source": "NTP", "device_utc": marca}
        else:
            assert v1["time"]["source"] == "NONE" and "device_utc" not in v1["time"]
        assert v1["time"]["uptime_ms"] == original["time"]["uptime_ms"]


def test_el_payload_original_es_reconstruible(filas: list[dict[str, Any]]) -> None:
    for fila in filas[:500]:
        v1 = json.loads(convertir(fila).payload)
        legado = v1["ext"]["enose_legado"]
        data = {k: v for k, v in v1["data"].items() if k != "lecturas"}
        assert {**data, **legado["original"]} == fila["payload"]
        assert legado["payload_sha256"] == fila["payload_sha256"]
        assert legado["message_instance_id"] == fila["legacy_id"]


def test_lecturas_solo_copian_valores(filas: list[dict[str, Any]]) -> None:
    original = filas[0]["payload"]
    planas = lecturas(original)
    copiados = {mq["name"].lower(): mq for mq in original["mq"]}
    for nombre, mq in copiados.items():
        assert planas[f"{nombre}_rs_ohms"] == mq["rs_ohms"]
        assert planas[f"{nombre}_vout_v"] == mq["vout_v"]
    assert planas["wifi_rssi_dbm"] == original["connectivity"]["wifi"]["rssi_dbm"]


def test_reenvio_identico_tiene_la_misma_huella(filas: list[dict[str, Any]]) -> None:
    por_identidad: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
    for fila in filas:
        clave = (fila["node_id"], fila["boot_counter"], fila["sample_sequence"])
        por_identidad.setdefault(clave, []).append(fila)
    iguales = conflictos = 0
    for grupo in por_identidad.values():
        if len(grupo) < 2:
            continue
        huellas = {observation_sha256(json.loads(convertir(f).payload)) for f in grupo}
        mismas = len({json.dumps(f["payload"]["time"], sort_keys=True) for f in grupo}) == 1
        if mismas:
            iguales += 1
            assert len(huellas) == 1
        else:
            conflictos += 1
            assert len(huellas) > 1
    # node-001 arranque 0: varios arranques reales con boot_counter=0 (NVS sin contador):
    # 52 identidades con observaciones distintas, 106 recepciones IDENTITY_CONFLICT al cargar
    assert iguales > 0 and conflictos == 52


def test_identidad_incoherente_no_se_importa(filas: list[dict[str, Any]]) -> None:
    fila = json.loads(json.dumps(filas[0]))
    fila["sample_sequence"] += 1
    with pytest.raises(ConversionError):
        convertir(fila)


def test_sin_delivery_se_importa_como_live_y_se_marca() -> None:
    fila = next(f for f in _filas() if "delivery" not in f["payload"])
    v1 = json.loads(convertir(fila).payload)
    assert v1["delivery"] == {"type": "LIVE"}
    assert v1["ext"]["enose_legado"]["delivery_declarado"] is False


def test_seudonimos_estables_por_valor() -> None:
    s = Seudonimizador()
    a, rutas = s.aplicar({"connectivity": {"wifi": {"ssid": "RED-CASA", "ip": "10.0.0.2"}}})
    b, _ = s.aplicar({"connectivity": {"wifi": {"ssid": "RED-CASA", "ip": "10.0.0.3"}}})
    assert (
        a["connectivity"]["wifi"]["ssid"] == b["connectivity"]["wifi"]["ssid"] == "redactado-wifi-1"
    )
    assert a["connectivity"]["wifi"]["ip"] != b["connectivity"]["wifi"]["ip"]
    assert rutas == ["connectivity.wifi.ssid", "connectivity.wifi.ip"]


def test_esquema_enose_v2_v2_es_igual_en_docs_y_worker() -> None:
    nombre = "enose-v2.v2.schema.json"
    docs = REPO / "docs" / "contracts" / "v1" / "device-types" / nombre
    worker = REPO / "worker" / "src" / "worker" / "contract" / "schemas" / "device-types" / nombre
    assert docs.read_bytes() == worker.read_bytes()
