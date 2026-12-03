"""Conversión de una recepción de E-NOSE Fase II al contrato v1 (ADR-003).

Entrada: una fila de ``message_instances`` del PostgreSQL de E-NOSE (cada recepción MQTT,
incluidos duplicados, huecos y fuera de orden), ya seudonimizada por ``exportar_legado.py``.

Salida: los bytes del mensaje v1 que habría publicado el nodo, el topic v1 y el instante
en que el servidor E-NOSE lo recibió. El importador los pasa al mismo
``IngestRepository.handle`` del worker, así que la validación, la huella y la
clasificación son las de producción.

Qué se conserva y dónde (sin inventar nada):

- ``node.id``, ``node.boot_counter``, ``sampling.sample_sequence``: idénticos; el topic es
  ``iot/v1/{tenant}/{node.id}/telemetry``.
- ``sampling.sample_period_ms`` → ``sampling.period_ms``; ``node.firmware`` y
  ``node.reset_reason`` → iguales.
- ``time.ntp_synced`` + ``timestamp_utc`` → ``time.source = NTP`` con ``device_utc``; sin NTP
  → ``NONE`` sin ``device_utc``. ``uptime_ms`` igual; ``last_sync_epoch_s`` →
  ``last_sync_utc`` solo si hubo sincronización.
- ``delivery.type`` igual; si el firmware no lo enviaba → ``LIVE`` (ver abajo).
- ``mq``, ``adc``, ``environment``, ``device_health``, ``connectivity`` → ``data`` sin
  cambios (salvo la seudonimización de ``connectivity.wifi``).
- columna ``server_received_at`` → ``raw_messages.server_received_at`` (no la hora de carga).
- todo lo demás del payload original (``alias``, ``clock_drift_ms``…) →
  ``ext.enose_legado.original`` tal cual.

``data.lecturas`` es una proyección plana y determinista de las secciones anteriores
(p. ej. ``mq135_rs_ohms``) para que el catálogo de campos de la API las ofrezca en las
gráficas: la API no enumera arrays. No añade información: cada valor es una copia de uno
que ya está en ``data``.

Supuesto declarado: los mensajes sin ``delivery`` vienen del firmware de agosto de 2026,
anterior al backlog en flash; ese firmware solo publicaba al tomar la muestra, así que se
importan como ``LIVE`` y se marca ``ext.enose_legado.delivery_declarado = false``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from enose_legado import IMPORTER_VERSION

DEVICE_TYPE_ID = "enose-v2"
DEVICE_TYPE_VERSION = 2
TENANT_POR_DEFECTO = "enose-fase2"
RECEIVER_ID = "importador-enose"
BROKER_ID = "hivemq-cloud-enose-fase2"

# Secciones del payload E-NOSE que pasan a data sin cambios.
SECCIONES_DATA = ("mq", "adc", "environment", "device_health", "connectivity")
# Secciones que forman el sobre v1 y se guardan además tal cual en ext.
SECCIONES_SOBRE = ("schema_version", "message_type", "node", "time", "sampling", "delivery")


class ConversionError(ValueError):
    """La fila no se puede expresar en v1 sin inventar datos."""


@dataclass(frozen=True, slots=True)
class MensajeV1:
    legacy_id: int
    topic: str
    payload: bytes
    server_received_at: datetime
    node_id: str
    alias: str | None


def _epoch_a_utc(segundos: Any) -> str | None:
    if isinstance(segundos, bool) or not isinstance(segundos, int) or segundos <= 0:
        return None
    return datetime.fromtimestamp(segundos, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tiempo(original: dict[str, Any]) -> dict[str, Any]:
    t = original.get("time")
    if not isinstance(t, dict):
        raise ConversionError("el payload no tiene la sección time")
    marca = t.get("timestamp_utc")
    sincronizado = t.get("ntp_synced") is True
    tiempo: dict[str, Any]
    if isinstance(marca, str) and marca != "":
        if not sincronizado:
            # No aparece en los datos de E-NOSE; si apareciera, el reloj no venía de NTP.
            tiempo = {"source": "ESTIMATED", "device_utc": marca}
        else:
            tiempo = {"source": "NTP", "device_utc": marca}
            ultima = _epoch_a_utc(t.get("last_sync_epoch_s"))
            if ultima is not None:
                tiempo["last_sync_utc"] = ultima
    else:
        tiempo = {"source": "NONE"}
    uptime = t.get("uptime_ms")
    if isinstance(uptime, int) and not isinstance(uptime, bool) and uptime >= 0:
        tiempo["uptime_ms"] = uptime
    return tiempo


def _num(valor: Any) -> float | int | None:
    if isinstance(valor, bool) or not isinstance(valor, int | float):
        return None
    return valor


def _clave(nombre: Any) -> str | None:
    if not isinstance(nombre, str) or nombre == "":
        return None
    limpio = "".join(c if c.isalnum() else "_" for c in nombre.lower()).strip("_")
    return limpio or None


def lecturas(original: dict[str, Any]) -> dict[str, Any]:
    """Proyección plana de las lecturas (copias de valores existentes, nunca derivadas)."""
    out: dict[str, Any] = {}
    for mq in original.get("mq") or []:
        if not isinstance(mq, dict) or (k := _clave(mq.get("name"))) is None:
            continue
        out[f"{k}_vout_v"] = _num(mq.get("vout_v"))
        out[f"{k}_rs_ohms"] = _num(mq.get("rs_ohms"))
        out[f"{k}_vref_v"] = _num(mq.get("vref_v"))
    env = original.get("environment") or {}
    for sonda in env.get("ds18b20") or []:
        if not isinstance(sonda, dict) or (k := _clave(sonda.get("linked_mq"))) is None:
            continue
        valor = _num(sonda.get("temperature_c")) if sonda.get("valid") is True else None
        out[f"{k}_temperature_c"] = valor
    for nombre in ("bme280", "bmp280"):
        s = env.get(nombre)
        if not isinstance(s, dict):
            continue
        valido = s.get("valid") is True
        out[f"{nombre}_temperature_c"] = _num(s.get("temperature_c")) if valido else None
        out[f"{nombre}_pressure_pa"] = _num(s.get("pressure_pa")) if valido else None
        if "humidity_percent" in s:
            out[f"{nombre}_humidity_pct"] = _num(s.get("humidity_percent")) if valido else None
    for canal in (original.get("adc") or {}).get("channels") or []:
        if isinstance(canal, dict) and canal.get("sensor_name") == "VIN_REFERENCE":
            valor = _num(canal.get("voltage_v")) if canal.get("valid") is True else None
            out["vin_reference_v"] = valor
    wifi = ((original.get("connectivity") or {}).get("wifi")) or {}
    if isinstance(wifi, dict):
        out["wifi_rssi_dbm"] = _num(wifi.get("rssi_dbm"))
    salud = original.get("device_health") or {}
    if isinstance(salud, dict):
        out["heap_bytes"] = _num(salud.get("heap_bytes"))
    return out


def convertir(fila: dict[str, Any], tenant: str = TENANT_POR_DEFECTO) -> MensajeV1:
    """Convierte una fila exportada por ``exportar_legado.py`` en un mensaje v1."""
    original = fila["payload"]
    if not isinstance(original, dict):
        raise ConversionError("payload no es un objeto JSON")
    nodo = original.get("node") or {}
    muestreo = original.get("sampling") or {}
    node_id = nodo.get("id")
    boot = nodo.get("boot_counter")
    seq = muestreo.get("sample_sequence")
    # Coherencia con las columnas que E-NOSE extrajo al recibir: si no cuadran, no se importa.
    if (node_id, boot, seq) != (fila["node_id"], fila["boot_counter"], fila["sample_sequence"]):
        raise ConversionError(
            f"identidad del payload {(node_id, boot, seq)} distinta de la de la fila "
            f"{(fila['node_id'], fila['boot_counter'], fila['sample_sequence'])}"
        )
    faltan = [s for s in SECCIONES_DATA if s not in original]
    if faltan:
        raise ConversionError(f"faltan secciones de data: {', '.join(faltan)}")

    entrega = original.get("delivery")
    tipo_entrega = entrega.get("type") if isinstance(entrega, dict) else None
    declarado = tipo_entrega in ("LIVE", "BACKLOG")

    sobre_nodo: dict[str, Any] = {"id": node_id, "boot_counter": boot}
    for clave in ("firmware", "reset_reason"):
        if isinstance(nodo.get(clave), str):
            sobre_nodo[clave] = nodo[clave]
    sampling: dict[str, Any] = {"sample_sequence": seq}
    periodo = muestreo.get("sample_period_ms")
    if isinstance(periodo, int) and not isinstance(periodo, bool) and periodo >= 0:
        sampling["period_ms"] = periodo

    data = {s: original[s] for s in SECCIONES_DATA}
    data["lecturas"] = lecturas(original)
    otros = {k: v for k, v in original.items() if k not in SECCIONES_DATA}

    mensaje = {
        "schema_version": "1.0",
        "message_type": "telemetry",
        "device_type": {"id": DEVICE_TYPE_ID, "version": DEVICE_TYPE_VERSION},
        "node": sobre_nodo,
        "sampling": sampling,
        "time": _tiempo(original),
        "delivery": {"type": tipo_entrega if declarado else "LIVE"},
        "data": data,
        "ext": {
            "enose_legado": {
                "importador": IMPORTER_VERSION,
                "message_instance_id": fila["legacy_id"],
                "topic": fila["topic"],
                "server_received_at": fila["server_received_at"],
                "ingestion_status": fila["ingestion_status"],
                "canonical_measurement_id": fila.get("canonical_measurement_id"),
                "payload_sha256": fila["payload_sha256"],
                "seudonimizado": fila.get("redacted_paths") or [],
                "delivery_declarado": declarado,
                "original": otros,
            }
        },
    }
    recibido = datetime.fromisoformat(fila["server_received_at"])
    if recibido.tzinfo is None:
        raise ConversionError("server_received_at sin zona horaria")
    alias = nodo.get("alias") if isinstance(nodo.get("alias"), str) else None
    cuerpo = json.dumps(mensaje, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return MensajeV1(
        legacy_id=fila["legacy_id"],
        topic=f"iot/v1/{tenant}/{node_id}/telemetry",
        payload=cuerpo.encode("utf-8"),
        server_received_at=recibido.astimezone(UTC),
        node_id=str(node_id),
        alias=alias,
    )
