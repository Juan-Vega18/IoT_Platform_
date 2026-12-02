"""Siembra la demo con datos reales del pipeline: nodos simulados → Mosquitto → worker → PostgreSQL.

1. Da de alta, por la API, el tenant de la demo y sus nodos (como lo haría un operador).
2. Arranca la flota de ``worker/bench/simulator.py`` (banco de resiliencia, T2.8): boot_counter
   persistido, sample_sequence desde 0, QoS 1, backlog que solo se borra con el PUBACK y reloj
   NTP / ESTIMATED / NONE según el nodo.
3. Provoca, en un guion fijo, los casos que la interfaz debe hacer visibles: corte de red con
   reenvío BACKLOG, reinicio (nuevo arranque), hueco permanente, relleno fuera de orden,
   duplicado, conflicto de identidad y mensajes rechazados (JSON inválido, UTF-8 inválido,
   nodo desconocido y nodo dado de baja).
4. Sigue muestreando en vivo ``DEMO_MINUTOS`` y luego para: los nodos pasan a «atrasado» y
   «en silencio», que también es un estado que hay que ver.

Nada de esto escribe en la base de datos directamente: todo entra por MQTT y por la API.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

sys.path.insert(0, "/app/worker")
from bench.simulator import Fleet  # noqa: E402

log = logging.getLogger("demo")

API = os.environ.get("DEMO_API_URL", "http://127.0.0.1:8000/api/v1")
MQTT_HOST = os.environ.get("DEMO_MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("DEMO_MQTT_PORT", "1883"))
TENANT = os.environ.get("DEMO_TENANT", "lab-demo")
EMAIL = os.environ["DEMO_ADMIN_EMAIL"]
PASSWORD = os.environ["IOT_API_BOOTSTRAP_PASSWORD"]
RATE_HZ = float(os.environ.get("DEMO_RATE_HZ", "1"))
MINUTES = float(os.environ.get("DEMO_MINUTOS", "240"))
STATE_DIR = Path(os.environ.get("DEMO_STATE_DIR", "/var/lib/iot-demo/nodos"))

# Nodos que publican (el simulador asigna NTP, ESTIMATED, NONE, NTP por orden).
LIVE = ["sim-env-01", "sim-env-02", "sim-env-03", "sim-env-04"]
NEVER = "sim-env-05"  # registrado y sin datos: estado «sin datos»
RETIRED = "sim-env-06"  # dado de baja: lo que publique se rechaza con NODE_RETIRED
ALIASES = {
    "sim-env-01": "Sala limpia · reloj NTP",
    "sim-env-02": "Cámara fría · reloj estimado",
    "sim-env-03": "Pasillo · sin reloj",
    "sim-env-04": "Banco de pruebas · reloj NTP",
    NEVER: "Instalado, aún sin publicar",
    RETIRED: "Sensor retirado",
}


# ----------------------------------------------------------------------------- API
class Api:
    def __init__(self) -> None:
        self.token: str | None = None

    def call(self, method: str, path: str, body: dict[str, Any] | None = None,
             ok: tuple[int, ...] = (200, 201, 204)) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{API}{path}", data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                raw = res.read()
                return res.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code in ok:
                return exc.code, None
            detail = exc.read().decode(errors="replace")
            raise RuntimeError(f"{method} {path} → {exc.code}: {detail}") from None


def wait_api(api: Api) -> None:
    for _ in range(180):
        try:
            api.call("GET", "/health")
            return
        except (OSError, RuntimeError):
            time.sleep(1)
    raise SystemExit("La API no respondió en 180 s")


def register(api: Api) -> None:
    _, session = api.call("POST", "/auth/login", {"email": EMAIL, "password": PASSWORD})
    api.token = session["access_token"]
    user_id = session["user"]["user_id"]
    status, _ = api.call("POST", "/tenants", {"tenant_id": TENANT, "name": "Laboratorio de demostración",
                                             "owner_user_id": user_id}, ok=(201, 409))
    log.info("tenant %s: %s", TENANT, "creado" if status == 201 else "ya existía")
    for node_id in [*LIVE, NEVER, RETIRED]:
        status, _ = api.call("POST", f"/tenants/{TENANT}/nodes", {
            "node_id": node_id, "alias": ALIASES[node_id],
            "device_type_id": "generic-env", "device_type_version": 1,
        }, ok=(201, 409))
        log.info("nodo %s: %s", node_id, "registrado" if status == 201 else "ya existía")
    status, _ = api.call("POST", f"/nodes/{RETIRED}/retire",
                         {"reason": "Demostración: sensor sustituido"}, ok=(200, 409))
    log.info("nodo %s: %s", RETIRED, "dado de baja" if status == 200 else "ya estaba de baja")


# ----------------------------------------------------------------------------- MQTT crudo
def publish_raw(items: list[tuple[str, bytes]]) -> None:
    """Publica bytes tal cual (QoS 1) para producir rechazos que el worker debe guardar igual."""
    client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=f"demo-rechazos-{time.time_ns()}",
                         protocol=mqtt.MQTTv5)
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=10)
    client.loop_start()
    for topic, payload in items:
        client.publish(topic, payload, qos=1).wait_for_publish(10)
    client.loop_stop()
    client.disconnect()


def rejected_samples() -> list[tuple[str, bytes]]:
    topic = f"iot/v1/{TENANT}/sim-env-01/telemetry"
    envelope = {
        "schema_version": "1.0", "message_type": "telemetry",
        "device_type": {"id": "generic-env", "version": 1},
        "node": {"id": "sim-env-99", "boot_counter": 0, "firmware": "demo", "reset_reason": "POWERON"},
        "sampling": {"sample_sequence": 0, "period_ms": 1000},
        "time": {"source": "NONE", "uptime_ms": 1000},
        "delivery": {"type": "LIVE", "attempt": 1},
        "data": {"temperature_c": 21.0, "relative_humidity_pct": 40.0, "sensor_status": "OK"},
    }
    unknown = dict(envelope)
    retired = json.loads(json.dumps(envelope))
    retired["node"]["id"] = RETIRED
    return [
        (topic, b'{"schema_version":"1.0","message_type":"telemetry","node":{"id":"sim-env-01"'),
        (topic, b'{"schema_version":"1.0","note":"bytes no UTF-8 \xff\xfe aqu\xed"}'),
        (f"iot/v1/{TENANT}/sim-env-99/telemetry", json.dumps(unknown).encode()),
        (f"iot/v1/{TENANT}/{RETIRED}/telemetry", json.dumps(retired).encode()),
    ]


# ----------------------------------------------------------------------------- guion
def campaign(fleet: Fleet) -> None:
    n1, n2, n3, n4 = (fleet.nodes[n] for n in LIVE)

    def at(t: float, what: str) -> None:
        delay = t - (time.monotonic() - t0)
        if delay > 0:
            time.sleep(delay)
        log.info("t=%3.0f s  %s", t, what)

    t0 = time.monotonic()
    at(30, f"{n2.cfg.node_id} pierde la red 45 s: acumula en su backlog")
    n2.set_online(False)
    at(45, f"{n1.cfg.node_id} retiene 3 muestras: hueco de secuencia (GAP)")
    held = [n1.inject_skip() for _ in range(3)]
    at(60, f"{n4.cfg.node_id} se reinicia: nuevo boot_counter, secuencia desde 0")
    n4.reboot()
    at(75, f"{n2.cfg.node_id} recupera la red: reenvía su backlog como BACKLOG")
    n2.set_online(True)
    at(90, f"{n1.cfg.node_id} envía tarde 2 de las 3 retenidas (OUT_OF_ORDER); 1 queda perdida")
    for identity in held[:2]:
        n1.send_late(identity)
    at(100, f"{n3.cfg.node_id} reenvía una muestra ya confirmada (DUPLICATED)")
    n3.cfg.duplicate_rate = 1.0
    time.sleep(1.2 / RATE_HZ)
    n3.cfg.duplicate_rate = 0.0
    at(110, f"{n1.cfg.node_id} publica otra observación con una identidad ya usada (IDENTITY_CONFLICT)")
    n1.inject_conflict()
    at(120, "mensajes rechazados: JSON cortado, UTF-8 inválido, nodo desconocido, nodo de baja")
    publish_raw(rejected_samples())
    at(130, f"{n3.cfg.node_id} se reinicia sin red y vuelve 20 s después")
    n3.set_online(False)
    n3.reboot()
    at(150, f"{n3.cfg.node_id} vuelve a la red")
    n3.set_online(True)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("bench").setLevel(logging.WARNING)
    api = Api()
    wait_api(api)
    register(api)

    fleet = Fleet(TENANT, LIVE, MQTT_HOST, MQTT_PORT, RATE_HZ, STATE_DIR, seed=7)
    fleet.start()
    if not fleet.wait_connected(60):
        log.error("la flota no conectó con el broker en 60 s")
        return 1
    log.info("flota en vivo: %s a %.2f Hz", ", ".join(LIVE), RATE_HZ)
    campaign(fleet)
    log.info("guion terminado; muestreo en vivo durante %.0f min", MINUTES)
    time.sleep(MINUTES * 60)
    fleet.pause_sampling()
    drained = fleet.drain(120)
    fleet.stop()
    total = len(fleet.records())
    log.info("fin: %d muestras tomadas, backlog %s", total, "vacío" if drained else "SIN VACIAR")
    return 0 if drained else 1


if __name__ == "__main__":
    sys.exit(main())
