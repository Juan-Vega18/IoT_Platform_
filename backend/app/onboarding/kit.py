"""Kit de conexión del nodo: topic, JSON de ejemplo y fragmentos de código.

Los fragmentos siguen ADR-003 igual que ``firmware/reference-node``:

- ``boot_counter`` se persiste y se verifica ANTES de publicar nada;
- ``sample_sequence`` empieza en 0 en cada arranque y sube 1 por muestra tomada;
- QoS 1 con sesión persistente y client id = ``node_id``;
- una muestra solo sale del backlog con su PUBACK; un reenvío lleva la misma
  observación y solo cambia ``delivery``;
- sin lectura válida se envía ``null`` (nunca un valor inventado).

La contraseña MQTT nunca sale de la API después del alta: los fragmentos llevan el
marcador :data:`PASSWORD_PLACEHOLDER` y la interfaz lo sustituye en el navegador con
la contraseña recién emitida.
"""

from __future__ import annotations

import json
from typing import Any

from app.onboarding.schemas import BrokerInfo, OnboardingKit, Snippet

PASSWORD_PLACEHOLDER = "__MQTT_PASSWORD__"  # noqa: S105 - marcador, no es un secreto

RULES = [
    "Publica en el topic de telemetría con QoS 1 y sesión persistente; client id = node_id.",
    "Incrementa y guarda boot_counter en memoria no volátil ANTES de la primera publicación "
    "de cada arranque; nunca lo bajes.",
    "sample_sequence empieza en 0 en cada arranque y sube 1 por muestra TOMADA, aunque el "
    "sensor falle o no se pueda enviar.",
    "La identidad (node_id, boot_counter, sample_sequence) es de una sola observación: un "
    "reenvío lleva exactamente la misma observación; solo cambia delivery (BACKLOG, attempt).",
    "Una muestra sale del backlog solo cuando llega su PUBACK.",
    "Declara el reloj en time.source: NTP o GPS si está sincronizado, ESTIMATED si deriva "
    "desde la última sincronización, NONE (sin device_utc) si no hay hora.",
    "Sin lectura válida envía null en ese campo; nunca inventes un valor.",
    "Máximo 16 KiB por mensaje, UTF-8, sin claves duplicadas, sin NaN ni Infinity.",
]


def _example_value(name: str, prop: dict[str, Any]) -> Any:
    if "const" in prop:
        return prop["const"]
    if prop.get("enum"):
        return prop["enum"][0]
    types = prop.get("type")
    kinds = [types] if isinstance(types, str) else list(types or [])
    if "number" in kinds or "integer" in kinds:
        low = prop.get("minimum", prop.get("exclusiveMinimum"))
        high = prop.get("maximum", prop.get("exclusiveMaximum"))
        if isinstance(low, int | float) and isinstance(high, int | float):
            value: float = (low + high) / 2
        elif isinstance(low, int | float):
            value = low + (21.5 if low < 0 else 1)
            if name.endswith("_c") and low < -100:
                value = 21.5
        elif isinstance(high, int | float):
            value = high - 1
        else:
            value = 21.5
        return int(value) if "integer" in kinds and "number" not in kinds else round(value, 2)
    if "boolean" in kinds:
        return False
    if "string" in kinds:
        return "OK"
    if "object" in kinds:
        return {}
    if "array" in kinds:
        return []
    return None


def example_data(schema: dict[str, Any]) -> dict[str, Any]:
    """Un objeto ``data`` plausible que cumple el esquema del tipo de dispositivo."""
    props: dict[str, Any] = schema.get("properties") or {}
    return {name: _example_value(name, prop or {}) for name, prop in props.items()}


def example_payload(
    *,
    node_id: str,
    boot_counter: int,
    device_type_id: str,
    device_type_version: int,
    data: dict[str, Any],
    period_ms: int | None,
    firmware: str | None,
    clock_source: str,
) -> dict[str, Any]:
    node: dict[str, Any] = {"id": node_id, "boot_counter": boot_counter}
    if firmware:
        node["firmware"] = firmware
    sampling: dict[str, Any] = {"sample_sequence": 0}
    if period_ms:
        sampling["period_ms"] = period_ms
    time_block: dict[str, Any] = {"source": clock_source, "uptime_ms": 5123}
    if clock_source != "NONE":
        time_block["device_utc"] = "2026-12-02T18:00:00.000Z"
    if clock_source == "ESTIMATED":
        time_block["last_sync_utc"] = "2026-12-02T17:00:00.000Z"
        time_block["uncertainty_ms"] = 360
    return {
        "schema_version": "1.0",
        "message_type": "telemetry",
        "device_type": {"id": device_type_id, "version": device_type_version},
        "node": node,
        "sampling": sampling,
        "time": time_block,
        "delivery": {"type": "LIVE", "attempt": 1},
        "data": data,
    }


def _fill(template: str, values: dict[str, str]) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", value)
    return out


def _q(value: str) -> str:
    """Literal de cadena válido en Python y en C (los valores son ASCII: slugs y hosts)."""
    return json.dumps(value)


_PY_PI = '''#!/usr/bin/env python3
"""Nodo {{NODE_ID}} (Raspberry Pi o cualquier Linux) con el contrato v1 de la plataforma.

    python3 -m pip install "paho-mqtt>=2.1,<3"
    python3 {{FILE}}

Prueba corta: IOT_MAX_SAMPLES=5 python3 {{FILE}}
Mejor no dejes la contraseña en el archivo: exporta IOT_MQTT_PASSWORD y borra la línea.
"""

import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

BROKER_HOST = os.environ.get("IOT_MQTT_HOST", {{HOST}})
BROKER_PORT = int(os.environ.get("IOT_MQTT_PORT", "{{PORT}}"))
BROKER_TLS = os.environ.get("IOT_MQTT_TLS", "{{TLS_INT}}") == "1"
USERNAME = {{USERNAME}}
PASSWORD = os.environ.get("IOT_MQTT_PASSWORD", {{PASSWORD}})
NODE_ID = {{NODE_ID_Q}}
TOPIC = {{TOPIC}}
DEVICE_TYPE = {"id": {{DT_ID}}, "version": {{DT_VERSION}}}
INITIAL_BOOT_COUNTER = {{INITIAL_BOOT}}
PERIOD_S = {{PERIOD_S}}
FIRMWARE = "rpi-python-1.0"
STATE_DIR = Path(os.environ.get("IOT_STATE_DIR", str(Path.home() / ".iot-node")))
MAX_SAMPLES = int(os.environ.get("IOT_MAX_SAMPLES", "0"))  # 0 = sin límite


def read_sensors():
    """Sustituye por la lectura real. Sin lectura válida devuelve None en ese campo."""
    return {{DATA_PY}}


def next_boot_counter():
    """Incrementa y guarda boot_counter (escritura atómica + fsync + relectura)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / f"{NODE_ID}.boot_counter"
    stored = int(path.read_text()) if path.exists() else None
    boot = INITIAL_BOOT_COUNTER if stored is None else max(stored + 1, INITIAL_BOOT_COUNTER)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as fh:
        fh.write(str(boot))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    if int(path.read_text()) != boot:
        raise SystemExit("No se pudo guardar boot_counter: no se publica nada")
    return boot


def clock_synced():
    """True si systemd-timesyncd o chrony dicen que el reloj está sincronizado."""
    try:
        out = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        return out.stdout.strip() == "yes"
    except (OSError, subprocess.SubprocessError):
        return False


def utc(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def main():
    boot = next_boot_counter()  # antes de conectar y de publicar
    started = time.monotonic()
    client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=NODE_ID,
                         clean_session=False, protocol=mqtt.MQTTv311)
    client.username_pw_set(USERNAME, PASSWORD)
    if BROKER_TLS:
        client.tls_set()  # verifica el certificado del broker con las CA del sistema
    client.reconnect_delay_set(1, 30)
    client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=30)
    client.loop_start()

    backlog = []  # [observación, intentos]; sale solo con PUBACK
    seq = 0
    next_tick = time.monotonic()
    while MAX_SAMPLES == 0 or seq < MAX_SAMPLES or backlog:
        if MAX_SAMPLES == 0 or seq < MAX_SAMPLES:
            taken = time.time()
            uptime_ms = int((time.monotonic() - started) * 1000)
            if clock_synced():
                time_block = {"source": "NTP", "device_utc": utc(taken), "uptime_ms": uptime_ms}
            else:
                time_block = {"source": "NONE", "uptime_ms": uptime_ms}
            observation = {
                "schema_version": "1.0",
                "message_type": "telemetry",
                "device_type": DEVICE_TYPE,
                "node": {"id": NODE_ID, "boot_counter": boot, "firmware": FIRMWARE},
                "sampling": {"sample_sequence": seq, "period_ms": int(PERIOD_S * 1000)},
                "time": time_block,
                "data": read_sensors(),
            }
            seq += 1  # la muestra se consumió aunque no se pueda enviar
            backlog.append([observation, 0])

        while backlog and client.is_connected():
            observation, attempts = backlog[0]
            attempts += 1
            backlog[0][1] = attempts
            body = dict(observation)
            body["delivery"] = {"type": "LIVE" if attempts == 1 and len(backlog) == 1
                                else "BACKLOG", "attempt": attempts}
            info = client.publish(TOPIC, json.dumps(body, separators=(",", ":")), qos=1)
            try:
                info.wait_for_publish(timeout=10)
            except (RuntimeError, ValueError):
                break
            if not info.is_published():
                break
            backlog.pop(0)  # PUBACK recibido

        next_tick += PERIOD_S
        time.sleep(max(0.0, next_tick - time.monotonic()))
    client.loop_stop()
    client.disconnect()


if __name__ == "__main__":
    main()
'''

_MICROPYTHON = """# main.py: nodo {{NODE_ID}} en MicroPython (ESP32, ESP8266, Raspberry Pi Pico W).
# Contrato v1 de la plataforma. Necesita umqtt.simple (mip.install("umqtt.simple")).
import json
import os
import time

import machine
import network
import ntptime
from umqtt.simple import MQTTClient

WIFI_SSID = "mi-red"
WIFI_PASSWORD = "cambiar"
BROKER_HOST = {{HOST}}
BROKER_PORT = {{PORT}}
BROKER_TLS = {{TLS_PY}}
USERNAME = {{USERNAME}}
PASSWORD = {{PASSWORD}}
NODE_ID = {{NODE_ID_Q}}
TOPIC = {{TOPIC}}
DEVICE_TYPE = {"id": {{DT_ID}}, "version": {{DT_VERSION}}}
INITIAL_BOOT_COUNTER = {{INITIAL_BOOT}}
PERIOD_MS = {{PERIOD_MS}}
FIRMWARE = "mpy-1.0"
BACKLOG_MAX = 32  # muestras en RAM sin PUBACK; si se llena cae la más antigua (GAP)


def read_sensors():
    # Sustituye por la lectura real. Sin lectura válida: None en ese campo.
    return {{DATA_PY}}


def next_boot_counter():
    try:
        with open("boot_counter.txt") as f:
            stored = int(f.read())
    except (OSError, ValueError):
        stored = None
    boot = INITIAL_BOOT_COUNTER if stored is None else max(stored + 1, INITIAL_BOOT_COUNTER)
    with open("boot_counter.tmp", "w") as f:
        f.write(str(boot))
    os.rename("boot_counter.tmp", "boot_counter.txt")
    with open("boot_counter.txt") as f:
        if int(f.read()) != boot:
            raise RuntimeError("no se pudo guardar boot_counter")
    return boot


def wifi():
    sta = network.WLAN(network.STA_IF)
    sta.active(True)
    if not sta.isconnected():
        sta.connect(WIFI_SSID, WIFI_PASSWORD)
        for _ in range(100):
            if sta.isconnected():
                break
            time.sleep_ms(100)
    return sta.isconnected()


def utc_now():
    t = time.gmtime()
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % t[:6]


def connect():
    ssl_params = None
    if BROKER_TLS:
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode = ssl.CERT_REQUIRED
        with open("ca.der", "rb") as f:  # CA del broker en DER (HiveMQ: ISRG Root X1)
            ctx.load_verify_locations(cadata=f.read())
        ssl_params = ctx
    c = MQTTClient(NODE_ID, BROKER_HOST, port=BROKER_PORT, user=USERNAME,
                   password=PASSWORD, keepalive=30, ssl=ssl_params)
    c.connect(clean_session=False)
    return c


boot = next_boot_counter()  # antes de publicar nada
synced_at = None
seq = 0
backlog = []  # [observación, intentos]
client = None
while True:
    started = time.ticks_ms()
    if wifi() and (synced_at is None or time.ticks_diff(started, synced_at) > 3600000):
        try:
            ntptime.settime()
            synced_at = time.ticks_ms()
        except OSError:
            pass
    tb = {"source": "NONE", "uptime_ms": time.ticks_ms()}
    if synced_at is not None:
        tb = {"source": "NTP", "device_utc": utc_now(), "uptime_ms": time.ticks_ms()}
    obs = {
        "schema_version": "1.0",
        "message_type": "telemetry",
        "device_type": DEVICE_TYPE,
        "node": {"id": NODE_ID, "boot_counter": boot, "firmware": FIRMWARE},
        "sampling": {"sample_sequence": seq, "period_ms": PERIOD_MS},
        "time": tb,
        "data": read_sensors(),
    }
    seq += 1
    backlog.append([obs, 0])
    if len(backlog) > BACKLOG_MAX:
        backlog.pop(0)
    while backlog:
        try:
            if client is None:
                client = connect()
            o, attempts = backlog[0]
            attempts += 1
            backlog[0][1] = attempts
            body = dict(o)
            body["delivery"] = {"type": "LIVE" if attempts == 1 else "BACKLOG",
                                "attempt": attempts}
            client.publish(TOPIC, json.dumps(body), qos=1)  # espera el PUBACK
            backlog.pop(0)
        except OSError:
            client = None
            break
    time.sleep_ms(max(0, PERIOD_MS - time.ticks_diff(time.ticks_ms(), started)))
"""

_ESP_SECRETS = """// include/secrets.h del firmware de referencia (firmware/reference-node).
// NO lo subas al repositorio (está en .gitignore).
#pragma once

#define IOT_WIFI_SSID "mi-red"
#define IOT_WIFI_PASSWORD "cambiar"

#define IOT_MQTT_HOST {{HOST}}
#define IOT_MQTT_PORT {{PORT}}
#define IOT_MQTT_TLS {{TLS_INT}}
#define IOT_MQTT_USERNAME {{USERNAME}}
#define IOT_MQTT_PASSWORD {{PASSWORD}}

// CA que firma el certificado del broker (PEM). HiveMQ Cloud: ISRG Root X1.
#define IOT_MQTT_CA_CERT \\
  "-----BEGIN CERTIFICATE-----\\n" \\
  "...pega aquí la CA...\\n" \\
  "-----END CERTIFICATE-----\\n"

#define IOT_TENANT_ID {{TENANT_Q}}
#define IOT_NODE_ID {{NODE_ID_Q}}
#define IOT_INITIAL_BOOT_COUNTER {{INITIAL_BOOT}}ULL

// Tipo de dispositivo y periodo registrados en la plataforma.
#define IOT_DEVICE_TYPE_ID {{DT_ID}}
#define IOT_DEVICE_TYPE_VERSION {{DT_VERSION}}
#define IOT_SAMPLE_PERIOD_MS {{PERIOD_MS}}
"""


def build_kit(
    *,
    tenant_id: str,
    node_id: str,
    initial_boot_counter: int,
    device_type_id: str,
    device_type_version: int,
    data_schema: dict[str, Any],
    broker: BrokerInfo,
    profile: dict[str, Any] | None,
) -> OnboardingKit:
    base = f"iot/v1/{tenant_id}/{node_id}"
    topic = f"{base}/telemetry"
    profile = profile or {}
    sampling = profile.get("sampling") or {}
    hardware = profile.get("hardware") or {}
    period_ms = int(sampling.get("period_ms") or 5000)
    clock_source = str(sampling.get("clock_source") or "NTP")
    data = example_data(data_schema)
    payload = example_payload(
        node_id=node_id,
        boot_counter=initial_boot_counter,
        device_type_id=device_type_id,
        device_type_version=device_type_version,
        data=data,
        period_ms=period_ms,
        firmware=hardware.get("firmware_version"),
        clock_source=clock_source,
    )
    status = {
        "schema_version": "1.0",
        "message_type": "status",
        "device_type": {"id": device_type_id, "version": device_type_version},
        "node": {"id": node_id, "boot_counter": initial_boot_counter},
        "delivery": {"type": "LIVE"},
        "data": {"online": True},
    }
    py_file = f"nodo_{node_id.replace('-', '_')}.py"
    values = {
        "NODE_ID": node_id,
        "NODE_ID_Q": _q(node_id),
        "TENANT_Q": _q(tenant_id),
        "FILE": py_file,
        "HOST": _q(broker.host),
        "PORT": str(broker.port),
        "TLS_INT": "1" if broker.tls else "0",
        "TLS_PY": "True" if broker.tls else "False",
        "USERNAME": _q(node_id),
        "PASSWORD": _q(PASSWORD_PLACEHOLDER),
        "TOPIC": _q(topic),
        "DT_ID": _q(device_type_id),
        "DT_VERSION": str(device_type_version),
        "INITIAL_BOOT": str(initial_boot_counter),
        "PERIOD_S": repr(period_ms / 1000),
        "PERIOD_MS": str(period_ms),
        "DATA_PY": repr(data),
    }
    esp_notes = [
        "Copia el firmware de referencia (firmware/reference-node) y guarda esto como "
        "include/secrets.h.",
        "Compila y graba: pio run -e esp32dev -t upload -t monitor (o -e nodemcuv2 para ESP8266).",
        "Conecta tu sensor en readSensor() de src/main.cpp.",
    ]
    if broker.tls:
        esp_notes.append("Pega la CA del broker en IOT_MQTT_CA_CERT: con TLS se verifica siempre.")
    else:
        esp_notes.append(
            "Broker sin TLS: compila con -D IOT_ALLOW_INSECURE_MQTT (solo en una red local "
            "de pruebas)."
        )
    if device_type_id != "generic-env":
        esp_notes.append(
            f"El firmware de referencia arma `data` de generic-env; para {device_type_id} "
            "adapta buildGenericEnvData() con los campos de su esquema (ver el JSON de ejemplo)."
        )
    snippets = [
        Snippet(
            id="esp-reference",
            title="ESP32 / ESP8266 (Arduino + PlatformIO)",
            platforms=["esp32", "esp8266"],
            language="c",
            filename="include/secrets.h",
            code=_fill(_ESP_SECRETS, values),
            notes=esp_notes,
        ),
        Snippet(
            id="micropython",
            title="MicroPython (ESP32, ESP8266, Pico W)",
            platforms=["esp32", "esp8266", "rp2040"],
            language="python",
            filename="main.py",
            code=_fill(_MICROPYTHON, values),
            notes=[
                "Instala el cliente MQTT en la placa: import mip; mip.install('umqtt.simple').",
                "Escribe tu Wi-Fi en WIFI_SSID y WIFI_PASSWORD (no se guardan en la plataforma).",
                "Con TLS, copia la CA del broker en formato DER como ca.der en la placa.",
                "El backlog vive en RAM: un reinicio sin red pierde lo pendiente (se verá como "
                "GAP, nunca como dato falso).",
            ],
        ),
        Snippet(
            id="python-linux",
            title="Python (Raspberry Pi o Linux)",
            platforms=["raspberry-pi", "other"],
            language="python",
            filename=py_file,
            code=_fill(_PY_PI, values),
            notes=[
                'Instala el cliente: python3 -m pip install "paho-mqtt>=2.1,<3".',
                "Usa la hora del sistema solo si timedatectl dice que NTP está sincronizado; "
                "si no, envía time.source = NONE.",
                "Para una prueba corta: IOT_MAX_SAMPLES=5 python3 " + py_file + ".",
            ],
        ),
    ]
    return OnboardingKit(
        node_id=node_id,
        tenant_id=tenant_id,
        client_id=node_id,
        username=node_id,
        password_placeholder=PASSWORD_PLACEHOLDER,
        broker=broker,
        topic=topic,
        status_topic=f"{base}/status",
        initial_boot_counter=initial_boot_counter,
        device_type_id=device_type_id,
        device_type_version=device_type_version,
        example_payload=payload,
        example_status=status,
        rules=RULES,
        snippets=snippets,
    )
