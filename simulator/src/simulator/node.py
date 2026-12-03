"""Nodo simulado configurable, construido sobre ``worker/bench/simulator.py`` SIN modificarlo.

Del banco de resiliencia se reutiliza todo lo que importa para la identidad (ADR-003 §5):
``boot_counter`` persistido antes de publicar, ``sample_sequence`` desde 0 en cada
arranque, backlog en archivo que solo se vacía con el PUBACK, reenvío BACKLOG con la
misma observación, reloj NTP / ESTIMATED / NONE, reinicios y cortes de red.

Esta subclase solo cambia:

- ``data``, ``device_type`` y ``firmware`` según la configuración de la interfaz;
- la conexión: usuario, contraseña y TLS del broker real; client id = ``node_id``;
- los huecos (muestras tomadas que nunca se envían → GAP en el servidor);
- reinicios y cortes periódicos, y la compactación del backlog para corridas largas.
"""

from __future__ import annotations

import json
import os
import random
import ssl
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from simulator.generator import DataGenerator


def load_bench(bench_dir: Path) -> Any:
    """Importa ``bench.simulator`` desde la carpeta del worker (no está en su wheel)."""
    if str(bench_dir) not in sys.path:
        sys.path.insert(0, str(bench_dir))
    import bench.simulator as bench  # noqa: PLC0415

    return bench


@dataclass(frozen=True)
class Broker:
    host: str
    port: int
    tls: bool
    username: str | None
    password: str | None
    ca_file: str | None


@dataclass(frozen=True)
class NodeSpec:
    node_id: str
    tenant_id: str
    device_type_id: str
    device_type_version: int
    config: dict[str, Any]
    revision: int


def make_node(bench: Any, spec: NodeSpec, broker: Broker, state_dir: Path) -> Any:
    """Crea la subclase sobre la clase del banco cargada en tiempo de ejecución."""
    base = bench.SimulatedNode
    mqtt = bench.mqtt
    callback_api = bench.CallbackAPIVersion
    cfg = spec.config

    class PlatformNode(base):  # type: ignore[misc, valid-type]
        def __init__(self) -> None:
            super().__init__(
                bench.NodeConfig(
                    node_id=spec.node_id,
                    tenant=spec.tenant_id,
                    host=broker.host,
                    port=broker.port,
                    rate_hz=float(cfg["rate_hz"]),
                    time_source=cfg.get("time_source", "NTP"),
                    state_dir=state_dir,
                    duplicate_rate=float(cfg.get("duplicate_rate", 0)),
                    clock_offset_s=float(cfg.get("clock_offset_s", 0)),
                    seed=int(cfg.get("seed", 0)),
                )
            )
            self.spec = spec
            self.published = 0
            self.gaps_injected = 0
            self.last_error: str | None = None
            self._gen = DataGenerator(cfg, int(cfg.get("seed", 0)) + 17)
            self._chaos_rng = random.Random(int(cfg.get("seed", 0)) + 31)
            self._stop_chaos = threading.Event()

        # ---------------------------------------------------- contenido
        def _observation(self, seq: int, taken_at: float) -> dict[str, Any]:
            obs: dict[str, Any] = super()._observation(seq, taken_at)
            obs["device_type"] = {"id": spec.device_type_id, "version": spec.device_type_version}
            obs["node"]["firmware"] = str(cfg.get("firmware", "sim-1.0"))
            obs["data"] = self._gen.sample(taken_at)
            return obs

        def take_sample(self) -> Any:
            gap_rate = float(cfg.get("gap_rate", 0))
            if gap_rate and self._chaos_rng.random() < gap_rate:
                self.gaps_injected += 1
                return self.inject_skip()  # tomada y nunca enviada: GAP en el servidor
            return super().take_sample()

        def _acked(self, mid: int) -> None:
            entry = self._inflight.get(mid)
            first = False
            if entry is not None:
                rec = self.records.get(entry[0])
                first = rec is not None and rec.puback_at is None
            super()._acked(mid)
            if first:
                self.published += 1

        # ---------------------------------------------------- conexión
        def _connect_once(self) -> bool:
            client = mqtt.Client(callback_api.VERSION2, client_id=spec.node_id,
                                 protocol=mqtt.MQTTv311, clean_session=False)
            if broker.username:
                client.username_pw_set(broker.username, broker.password)
            if broker.tls:
                client.tls_set(ca_certs=broker.ca_file, cert_reqs=ssl.CERT_REQUIRED)
            client.max_inflight_messages_set(20)
            client.max_queued_messages_set(0)
            connected = threading.Event()
            client.on_connect = lambda *a: connected.set()
            client.on_publish = self._on_publish
            client.on_disconnect = self._on_disconnect
            try:
                client.connect(broker.host, broker.port, keepalive=15)
            except OSError as exc:
                self.last_error = f"Sin conexión con el broker: {type(exc).__name__}"
                return False
            client.loop_start()
            if not connected.wait(5) or not client.is_connected():
                self.last_error = "El broker no aceptó la conexión (credenciales o TLS)"
                self._close_client(client)
                return False
            with self._lock:
                if not self._online or not self._running:
                    self._close_client(client)
                    return False
                self.last_error = None
                self._client = client
                self._connected = True
                for rec in sorted(self._pending.values(),
                                  key=lambda r: (r.boot_counter, r.sample_sequence)):
                    self._publish(rec, "BACKLOG")
            return True

        # ---------------------------------------------------- fallos programados
        def start(self) -> None:
            super().start()
            if cfg.get("reboot_every_s") or cfg.get("outage_every_s"):
                threading.Thread(target=self._chaos_loop, daemon=True,
                                 name=f"{spec.node_id}-chaos").start()

        def _chaos_loop(self) -> None:
            reboot_every = cfg.get("reboot_every_s")
            outage_every = cfg.get("outage_every_s")
            now = time.monotonic()
            next_reboot = now + float(reboot_every) if reboot_every else None
            next_outage = now + float(outage_every) if outage_every else None
            while not self._stop_chaos.wait(0.5):
                now = time.monotonic()
                if next_reboot is not None and now >= next_reboot:
                    self.reboot()  # nuevo boot_counter, sample_sequence desde 0
                    next_reboot = now + float(reboot_every)
                if next_outage is not None and now >= next_outage:
                    self.set_online(False)  # acumula en el backlog
                    if self._stop_chaos.wait(float(cfg.get("outage_duration_s", 20))):
                        return
                    self.set_online(True)  # reenvía como BACKLOG
                    next_outage = time.monotonic() + float(outage_every)

        def stop(self) -> None:
            self._stop_chaos.set()
            super().stop()

        # ---------------------------------------------------- corridas largas
        def compact(self) -> None:
            """Olvida en memoria y en el archivo lo ya confirmado; conserva el backlog."""
            with self._lock:
                self.records = {i: r for i, r in self.records.items() if i in self._pending}
                tmp = self._backlog_file.with_suffix(".tmp")
                with open(tmp, "w") as fh:
                    for identity, rec in sorted(self._pending.items()):
                        fh.write(json.dumps({"op": "add", "id": list(identity),
                                             "obs": rec.observation}, separators=(",", ":")))
                        fh.write("\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, self._backlog_file)

        def report(self) -> dict[str, Any]:
            with self._lock:
                error = self.last_error if not self._connected and self._online else None
                return {
                    "boot_counter": self.boot_counter,
                    "sample_sequence": self._seq - 1 if self._seq else None,
                    "published": self.published,
                    "pending": len(self._pending),
                    "error": error,
                }

    return PlatformNode()
