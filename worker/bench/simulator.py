"""Simulador de N nodos del contrato v1 (ADR-003 §3-§5).

Cada nodo:

- persiste ``boot_counter`` en un JSON propio y lo incrementa ANTES de la
  primera publicación de cada arranque (ADR-003 §5.1);
- numera ``sample_sequence`` desde 0 en cada arranque, una por muestra tomada;
- guarda cada muestra en un backlog local (memoria + archivo JSONL) antes de
  publicarla con QoS 1, y solo la borra al recibir el PUBACK;
- si está desconectado acumula; al reconectar reenvía el backlog con
  ``delivery.type = BACKLOG`` y la misma observación (node, sampling, time, data);
- declara su reloj con ``time.source`` (NTP con ``device_utc``, ESTIMATED con
  deriva, NONE sin ``device_utc``).

El backlog sobrevive a un reinicio del nodo (simula flash), así que el banco
espera 0 observaciones perdidas en todos los escenarios.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import random
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.reasoncodes import ReasonCode

logger = logging.getLogger(__name__)

TimeSource = Literal["NTP", "ESTIMATED", "NONE"]
TIME_SOURCES: tuple[TimeSource, ...] = ("NTP", "ESTIMATED", "NONE")
DEVICE_TYPE = {"id": "generic-env", "version": 1}
Identity = tuple[str, int, int]


def _utc(ts: float) -> str:
    """RFC 3339 en UTC con milisegundos y ``Z`` (ADR-003 §3)."""
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@dataclass
class SampleRecord:
    """Lo que el nodo sabe de una muestra: es la verdad de referencia del banco."""

    node_id: str
    boot_counter: int
    sample_sequence: int
    taken_at: float
    observation: dict[str, Any]
    publishes: list[tuple[float, str]] = field(default_factory=list)
    puback_at: float | None = None
    puback_delivery: str | None = None

    @property
    def identity(self) -> Identity:
        return (self.node_id, self.boot_counter, self.sample_sequence)

    @property
    def first_live_publish(self) -> float | None:
        return next((t for t, kind in self.publishes if kind == "LIVE"), None)

    def to_json(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "boot_counter": self.boot_counter,
            "sample_sequence": self.sample_sequence,
            "taken_at": self.taken_at,
            "publishes": [{"at": t, "delivery": kind} for t, kind in self.publishes],
            "puback_at": self.puback_at,
            "puback_delivery": self.puback_delivery,
        }


@dataclass
class NodeConfig:
    node_id: str
    tenant: str
    host: str
    port: int
    rate_hz: float
    time_source: TimeSource
    state_dir: Path
    duplicate_rate: float = 0.0
    clock_offset_s: float = 0.0
    seed: int = 0


class SimulatedNode:
    """Un nodo con su propio cliente MQTT, hilo de muestreo y backlog persistente."""

    def __init__(self, cfg: NodeConfig) -> None:
        self.cfg = cfg
        self.topic = f"iot/v1/{cfg.tenant}/{cfg.node_id}/telemetry"
        self._rng = random.Random(cfg.seed)
        self._lock = threading.RLock()
        self._state_file = cfg.state_dir / f"{cfg.node_id}.state.json"
        self._backlog_file = cfg.state_dir / f"{cfg.node_id}.backlog.jsonl"
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.records: dict[Identity, SampleRecord] = {}
        self._pending: dict[Identity, SampleRecord] = {}  # backlog: tomado y sin PUBACK
        self._inflight: dict[int, tuple[Identity, str]] = {}  # mid -> identidad, tipo
        self._client: mqtt.Client | None = None
        self._connected = False
        self._online = True
        self._running = False
        self._sampling = False
        self.boot_counter = -1
        self._seq = 0
        self._boot_started = time.monotonic()
        self._last_sync = time.time()
        self._threads: list[threading.Thread] = []
        # paho llama a on_publish con su mutex interno tomado; si el callback
        # esperara nuestro lock mientras otro hilo publica, habría interbloqueo.
        # Los callbacks solo encolan; este hilo los procesa con nuestro lock.
        self._events: queue.SimpleQueue[tuple[str, mqtt.Client, int, bool]] = queue.SimpleQueue()
        self.reboots = 0
        self.duplicates_injected = 0
        self.conflicts_injected: list[Identity] = []

    # ------------------------------------------------------------------ arranque
    def _boot(self) -> None:
        """Incrementa y persiste boot_counter antes de cualquier publicación."""
        previous = -1
        if self._state_file.exists():
            previous = int(json.loads(self._state_file.read_text())["boot_counter"])
        boot = previous + 1
        tmp = self._state_file.with_suffix(".tmp")
        with open(tmp, "w") as fh:
            json.dump({"boot_counter": boot}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self._state_file)
        with self._lock:
            self.boot_counter = boot
            self._seq = 0
            self._boot_started = time.monotonic()

    def _backlog_append(self, event: dict[str, Any]) -> None:
        with open(self._backlog_file, "a") as fh:
            fh.write(json.dumps(event, separators=(",", ":")) + "\n")

    def start(self) -> None:
        self._boot()
        self._running = True
        self._sampling = True
        for target in (self._sample_loop, self._connection_loop, self._event_loop):
            thread = threading.Thread(target=target, name=f"{self.cfg.node_id}-{target.__name__}",
                                      daemon=True)
            thread.start()
            self._threads.append(thread)

    # ------------------------------------------------------------------ muestras
    def _observation(self, seq: int, taken_at: float) -> dict[str, Any]:
        uptime_ms = int((time.monotonic() - self._boot_started) * 1000)
        source = self.cfg.time_source
        time_block: dict[str, Any] = {"source": source, "uptime_ms": uptime_ms}
        if source == "NTP":
            time_block["device_utc"] = _utc(taken_at)
        elif source == "ESTIMATED":
            time_block["device_utc"] = _utc(taken_at + self.cfg.clock_offset_s)
            time_block["last_sync_utc"] = _utc(self._last_sync)
            time_block["uncertainty_ms"] = 250
        data = {
            "temperature_c": round(self._rng.uniform(18.0, 26.0), 3),
            "relative_humidity_pct": round(self._rng.uniform(30.0, 60.0), 2),
            "sensor_status": "OK",
        }
        return {
            "schema_version": "1.0",
            "message_type": "telemetry",
            "device_type": DEVICE_TYPE,
            "node": {"id": self.cfg.node_id, "boot_counter": self.boot_counter,
                     "firmware": "bench-1.0", "reset_reason": "POWERON"},
            "sampling": {"sample_sequence": seq, "period_ms": int(1000 / self.cfg.rate_hz)},
            "time": time_block,
            "data": data,
        }

    def take_sample(self) -> SampleRecord:
        """Toma una muestra y la persiste en el backlog antes de intentar enviarla."""
        with self._lock:
            taken_at = time.time()
            seq = self._seq
            self._seq += 1
            rec = SampleRecord(self.cfg.node_id, self.boot_counter, seq, taken_at,
                               self._observation(seq, taken_at))
            self.records[rec.identity] = rec
            self._pending[rec.identity] = rec
            self._backlog_append({"op": "add", "id": list(rec.identity), "obs": rec.observation})
            if self._connected:
                self._publish(rec, "LIVE")
            return rec

    def _sample_loop(self) -> None:
        period = 1.0 / self.cfg.rate_hz
        next_tick = time.monotonic()
        while self._running:
            if self._sampling:
                self.take_sample()
            next_tick += period
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_tick = time.monotonic()

    # ------------------------------------------------------------------ MQTT
    def _payload(self, rec: SampleRecord, delivery: str, attempt: int) -> bytes:
        envelope = dict(rec.observation)
        envelope["delivery"] = {"type": delivery, "attempt": attempt}
        return json.dumps(envelope, separators=(",", ":")).encode()

    def _publish(self, rec: SampleRecord, delivery: str, payload: bytes | None = None) -> None:
        client = self._client
        if client is None:
            return
        attempt = len(rec.publishes) + 1
        body = payload if payload is not None else self._payload(rec, delivery, attempt)
        rec.publishes.append((time.time(), delivery))
        info = client.publish(self.topic, body, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            return  # sigue en el backlog; se reenvía al reconectar
        self._inflight[info.mid] = (rec.identity, delivery)

    def _acked(self, mid: int) -> None:
        entry = self._inflight.pop(mid, None)
        if entry is None:
            return
        identity, delivery = entry
        rec = self.records[identity]
        if rec.puback_at is None:
            rec.puback_at = time.time()
            rec.puback_delivery = delivery
            self._backlog_append({"op": "ack", "id": list(identity)})
            if self._rng.random() < self.cfg.duplicate_rate:
                # Reenvío deliberado de la misma observación (ADR-003 §5.3).
                self.duplicates_injected += 1
                self._publish(rec, delivery)
        self._pending.pop(identity, None)

    def _on_publish(self, client: mqtt.Client, _ud: object, mid: int, reason: ReasonCode,
                    _props: object) -> None:
        self._events.put(("puback", client, mid, bool(reason.is_failure)))

    def _on_disconnect(self, client: mqtt.Client, *_args: object) -> None:
        self._events.put(("disconnect", client, 0, False))

    def _event_loop(self) -> None:
        while self._running:
            try:
                kind, client, mid, failed = self._events.get(timeout=0.2)
            except queue.Empty:
                continue
            with self._lock:
                if client is not self._client:
                    continue
                if kind == "disconnect":
                    self._drop_connection()
                elif mid not in self._inflight:
                    # Sin registro: el conflicto inyectado (no es una muestra). Como
                    # publish() y el registro del mid ocurren con el lock tomado, un
                    # PUBACK nunca se procesa antes de registrarse su mid.
                    continue
                elif failed:
                    self._inflight.pop(mid, None)
                else:
                    self._acked(mid)

    def _drop_connection(self) -> None:
        """Pierde la conexión: lo enviado sin PUBACK vuelve al backlog."""
        client, self._client = self._client, None
        self._connected = False
        self._inflight.clear()
        if client is not None:
            threading.Thread(target=self._close_client, args=(client,), daemon=True).start()

    @staticmethod
    def _close_client(client: mqtt.Client) -> None:
        with contextlib.suppress(Exception):
            client.loop_stop()
        sock = client.socket()
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()

    def _connect_once(self) -> bool:
        client = mqtt.Client(CallbackAPIVersion.VERSION2,
                             client_id=f"{self.cfg.node_id}-b{self.boot_counter}-{time.time_ns()}",
                             protocol=mqtt.MQTTv5)
        client.max_inflight_messages_set(50)
        client.max_queued_messages_set(0)
        connected = threading.Event()
        client.on_connect = lambda *a: connected.set()
        client.on_publish = self._on_publish
        client.on_disconnect = self._on_disconnect
        try:
            client.connect(self.cfg.host, self.cfg.port, keepalive=5)
        except OSError:
            return False
        client.loop_start()
        if not connected.wait(5) or not client.is_connected():
            self._close_client(client)
            return False
        with self._lock:
            if not self._online or not self._running:
                self._close_client(client)
                return False
            self._client = client
            self._connected = True
            # Backlog pendiente, en orden de toma, como BACKLOG.
            for rec in sorted(self._pending.values(),
                              key=lambda r: (r.boot_counter, r.sample_sequence)):
                self._publish(rec, "BACKLOG")
        return True

    def _connection_loop(self) -> None:
        backoff = 0.2
        while self._running:
            with self._lock:
                need = self._online and not self._connected
            if need:
                if self._connect_once():
                    backoff = 0.2
                else:
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 2.0)
            else:
                time.sleep(0.05)

    # ------------------------------------------------------------------ fallos
    def set_online(self, online: bool) -> None:
        """Simula la pérdida o recuperación de la red (Wi-Fi) del nodo."""
        with self._lock:
            self._online = online
            if not online:
                self._drop_connection()

    def reboot(self) -> None:
        """Corte de energía: se pierde la conexión y la RAM, no la flash."""
        with self._lock:
            self._drop_connection()
            self.reboots += 1
            # El backlog en flash sobrevive: se reconstruye desde el archivo.
            self._pending = self._reload_backlog()
            self._boot()

    def _reload_backlog(self) -> dict[Identity, SampleRecord]:
        pending: dict[Identity, SampleRecord] = {}
        if not self._backlog_file.exists():
            return pending
        for line in self._backlog_file.read_text().splitlines():
            event = json.loads(line)
            identity: Identity = (event["id"][0], event["id"][1], event["id"][2])
            if event["op"] == "add":
                pending[identity] = self.records[identity]
            else:
                pending.pop(identity, None)
        return pending

    def inject_conflict(self) -> Identity | None:
        """Publica OTRA observación con una identidad ya confirmada (debe ser IDENTITY_CONFLICT)."""
        with self._lock:
            acked = [r for r in self.records.values() if r.puback_at is not None]
            if not acked or self._client is None:
                return None
            rec = acked[-1]
            forged = json.loads(self._payload(rec, "LIVE", 99))
            forged["data"]["temperature_c"] = -99.0
            payload = json.dumps(forged, separators=(",", ":")).encode()
            assert self._client is not None
            self._client.publish(self.topic, payload, qos=1)
            self.conflicts_injected.append(rec.identity)
            return rec.identity

    def inject_skip(self) -> Identity:
        """Toma una muestra que no se envía ahora (sale del backlog): provoca GAP."""
        with self._lock:
            taken_at = time.time()
            seq = self._seq
            self._seq += 1
            rec = SampleRecord(self.cfg.node_id, self.boot_counter, seq, taken_at,
                               self._observation(seq, taken_at))
            self.records[rec.identity] = rec
            return rec.identity

    def send_late(self, identity: Identity) -> None:
        """Envía tarde una muestra retenida (debe ser OUT_OF_ORDER)."""
        with self._lock:
            rec = self.records[identity]
            self._pending[identity] = rec
            self._backlog_append({"op": "add", "id": list(identity), "obs": rec.observation})
            if self._connected:
                self._publish(rec, "BACKLOG")

    # ------------------------------------------------------------------ cierre
    def pause_sampling(self) -> None:
        self._sampling = False

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    @property
    def connected(self) -> bool:
        return self._connected

    def stop(self) -> None:
        self._running = False
        with self._lock:
            self._drop_connection()


class Fleet:
    """Conjunto de nodos simulados de un tenant."""

    def __init__(self, tenant: str, node_ids: Iterable[str], host: str, port: int,
                 rate_hz: float, state_dir: Path, duplicate_rate: float = 0.0,
                 seed: int = 0) -> None:
        self.tenant = tenant
        self.nodes: dict[str, SimulatedNode] = {}
        for i, node_id in enumerate(node_ids):
            self.nodes[node_id] = SimulatedNode(NodeConfig(
                node_id=node_id, tenant=tenant, host=host, port=port, rate_hz=rate_hz,
                time_source=TIME_SOURCES[i % len(TIME_SOURCES)], state_dir=state_dir,
                duplicate_rate=duplicate_rate, clock_offset_s=2.5 if i % 3 == 1 else 0.0,
                seed=seed * 1000 + i,
            ))

    def __iter__(self) -> Iterator[SimulatedNode]:
        return iter(self.nodes.values())

    def start(self) -> None:
        for node in self:
            node.start()

    def wait_connected(self, timeout: float = 30) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(n.connected for n in self):
                return True
            time.sleep(0.1)
        return False

    def set_online(self, online: bool, node_ids: Iterable[str] | None = None) -> None:
        for node_id in node_ids if node_ids is not None else list(self.nodes):
            self.nodes[node_id].set_online(online)

    def pause_sampling(self) -> None:
        for node in self:
            node.pause_sampling()

    def drain(self, timeout: float) -> bool:
        """Espera a que todo el backlog de todos los nodos tenga PUBACK."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(n.pending_count == 0 for n in self):
                return True
            time.sleep(0.2)
        return False

    def stop(self) -> None:
        for node in self:
            node.stop()

    def records(self) -> list[SampleRecord]:
        return [rec for node in self for rec in node.records.values()]

    def write_jsonl(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as fh:
            for rec in sorted(self.records(), key=lambda r: r.identity):
                fh.write(json.dumps(rec.to_json(), separators=(",", ":")) + "\n")
