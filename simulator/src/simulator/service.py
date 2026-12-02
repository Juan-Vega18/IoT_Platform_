"""Reconciliación: lo que pide la interfaz (``simulated_nodes``) frente a lo que corre aquí.

Cada ``poll_s`` segundos:

1. lee la configuración deseada (``desired_state``, ``config``, ``config_revision``) y el
   estado del nodo (``nodes.status``);
2. arranca, detiene o reinicia nodos (una revisión nueva de la config = reinicio del
   nodo: nuevo ``boot_counter``, como un nodo físico reprogramado);
3. escribe su estado en las columnas ``reported_*`` (únicas que el rol puede tocar).

Un nodo dado de baja se detiene siempre: el worker rechazaría sus mensajes.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import psycopg
from psycopg.rows import dict_row

from simulator.config import Settings
from simulator.node import Broker, NodeSpec, load_bench, make_node

log = logging.getLogger("simulator")

_DESIRED_SQL = """
SELECT s.node_id, s.tenant_id, s.config, s.config_revision, s.desired_state,
       n.status AS node_status, n.device_type_id, n.device_type_version
FROM simulated_nodes s JOIN nodes n ON n.node_id = s.node_id
ORDER BY s.node_id
"""

_REPORT_SQL = """
UPDATE simulated_nodes
   SET reported_state = %(state)s, reported_config_revision = %(revision)s,
       reported_boot_counter = %(boot_counter)s, reported_sample_sequence = %(sample_sequence)s,
       reported_published = %(published)s, reported_pending = %(pending)s,
       reported_error = %(error)s, reported_at = clock_timestamp()
 WHERE node_id = %(node_id)s
"""

COMPACT_EVERY_S = 600


class Service:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.bench = load_bench(settings.bench_dir)
        self.broker = Broker(
            host=settings.mqtt_host,
            port=settings.mqtt_port,
            tls=settings.mqtt_tls,
            username=settings.mqtt_username,
            password=settings.mqtt_password,
            ca_file=settings.mqtt_ca_file,
        )
        self.running: dict[str, Any] = {}
        self.errors: dict[str, tuple[int, str]] = {}
        self._last_compact = time.monotonic()

    def _start(self, spec: NodeSpec) -> None:
        state_dir = self.settings.state_dir / spec.node_id
        node = make_node(self.bench, spec, self.broker, state_dir)
        node.start()
        self.running[spec.node_id] = node
        self.errors.pop(spec.node_id, None)
        log.info("nodo simulado %s arrancado (revisión %s, arranque %s)",
                 spec.node_id, spec.revision, node.boot_counter)

    def _stop(self, node_id: str) -> None:
        node = self.running.pop(node_id, None)
        if node is not None:
            node.stop()
            log.info("nodo simulado %s detenido", node_id)

    def reconcile(self, conn: psycopg.Connection[Any]) -> None:
        rows = conn.execute(_DESIRED_SQL).fetchall()
        wanted: set[str] = set()
        for row in rows:
            node_id = row["node_id"]
            want = row["desired_state"] == "running" and row["node_status"] == "active"
            current = self.running.get(node_id)
            if not want:
                self._stop(node_id)
                continue
            wanted.add(node_id)
            if current is not None and current.spec.revision == row["config_revision"]:
                continue
            if current is None and self.errors.get(node_id, (None,))[0] == row["config_revision"]:
                continue  # misma revisión que ya falló: no reintentar en bucle
            if current is None and len(self.running) >= self.settings.max_nodes:
                self.errors[node_id] = (row["config_revision"],
                                        f"Límite del servicio: {self.settings.max_nodes} nodos")
                continue
            self._stop(node_id)
            spec = NodeSpec(
                node_id=node_id,
                tenant_id=row["tenant_id"],
                device_type_id=row["device_type_id"],
                device_type_version=row["device_type_version"],
                config=row["config"],
                revision=row["config_revision"],
            )
            try:
                self._start(spec)
            except Exception as exc:  # noqa: BLE001 - se informa a la interfaz
                log.exception("no se pudo arrancar %s", node_id)
                self.errors[node_id] = (row["config_revision"], f"{type(exc).__name__}: {exc}")
        for node_id in list(self.running):
            if node_id not in wanted:
                self._stop(node_id)

        if time.monotonic() - self._last_compact > COMPACT_EVERY_S:
            for node in self.running.values():
                node.compact()
            self._last_compact = time.monotonic()

        for row in rows:
            node_id = row["node_id"]
            node = self.running.get(node_id)
            if node is not None:
                values = {"state": "running", "revision": node.spec.revision, **node.report()}
            elif node_id in self.errors:
                revision, error = self.errors[node_id]
                values = {"state": "error", "revision": revision, "boot_counter": None,
                          "sample_sequence": None, "published": None, "pending": None,
                          "error": error[:1000]}
            else:
                values = {"state": "stopped", "revision": row["config_revision"],
                          "boot_counter": None, "sample_sequence": None, "published": None,
                          "pending": None, "error": None}
            conn.execute(_REPORT_SQL, {"node_id": node_id, **values})

    def stop_all(self) -> None:
        for node_id in list(self.running):
            self._stop(node_id)

    def run_forever(self) -> None:
        while True:
            try:
                with psycopg.connect(self.settings.database_url, autocommit=True,
                                     row_factory=dict_row) as conn:
                    while True:
                        self.reconcile(conn)
                        time.sleep(self.settings.poll_s)
            except psycopg.OperationalError as exc:
                log.warning("sin base de datos (%s); los nodos siguen; reintento en 5 s",
                            type(exc).__name__)
                time.sleep(5)
