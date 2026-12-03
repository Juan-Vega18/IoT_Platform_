"""Contenedores, base de datos y procesos del worker para el banco."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import IO

import psycopg

BENCH_DIR = Path(__file__).resolve().parent
WORKER_DIR = BENCH_DIR.parent
COMPOSE_FILE = BENCH_DIR / "docker-compose.bench.yml"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class BenchStack:
    """Un PostgreSQL y un Mosquitto propios de una ejecución."""

    def __init__(self, run_id: str, run_dir: Path) -> None:
        self.project = f"iotbench-{run_id}"
        self.pg_port = free_port()
        self.mqtt_port = free_port()
        self.database_url = (
            f"postgresql://iot_bench:iot_bench_only@127.0.0.1:{self.pg_port}/iot_bench"
        )
        self.mosquitto_conf = BENCH_DIR / "mosquitto.bench.conf"
        if value := os.getenv("BENCH_MQTT_MAX_INFLIGHT"):
            limit = int(value)
            if not 1 <= limit <= 65535:
                raise ValueError("BENCH_MQTT_MAX_INFLIGHT debe estar entre 1 y 65535")
            lines = self.mosquitto_conf.read_text().splitlines()
            self.mosquitto_conf = (run_dir / "mosquitto.conf").resolve()
            self.mosquitto_conf.write_text("\n".join(
                f"max_inflight_messages {limit}" if line.startswith("max_inflight_messages ")
                else line for line in lines
            ) + "\n")

    def _compose(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = os.environ | {
            "BENCH_PG_PORT": str(self.pg_port),
            "BENCH_MQTT_PORT": str(self.mqtt_port),
            "BENCH_MOSQUITTO_CONF": str(self.mosquitto_conf),
        }
        return subprocess.run(
            ["docker", "compose", "-p", self.project, "-f", str(COMPOSE_FILE), *args],
            env=env, check=check, capture_output=True, text=True, timeout=180,
        )

    def up(self) -> None:
        self._compose("up", "-d", "--wait")
        self._wait_pg()
        self._wait_mqtt()

    def down(self) -> None:
        self._compose("unpause", "postgres", check=False)
        self._compose("down", "-v", "--remove-orphans", check=False)

    def _wait_pg(self, timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                with psycopg.connect(self.database_url, connect_timeout=2) as conn:
                    conn.execute("SELECT 1")
                return
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def _wait_mqtt(self, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                with socket.create_connection(("127.0.0.1", self.mqtt_port), timeout=2):
                    return
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.3)

    # Fallos de infraestructura.
    def pause_postgres(self) -> None:
        self._compose("pause", "postgres")

    def unpause_postgres(self) -> None:
        self._compose("unpause", "postgres")

    def stop_broker(self) -> None:
        """Parada ordenada: Mosquitto guarda su base de persistencia al salir."""
        self._compose("stop", "-t", "10", "mosquitto")

    def kill_broker(self) -> None:
        """Caída abrupta (SIGKILL): lo no guardado desde el último autosave se pierde."""
        self._compose("kill", "-s", "SIGKILL", "mosquitto")

    def start_broker(self) -> None:
        self._compose("start", "mosquitto")
        self._wait_mqtt()

    # Esquema y catálogo.
    def migrate_and_seed(self, tenant: str, nodes: list[str]) -> None:
        env = os.environ | {"DATABASE_URL": self.database_url}
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=WORKER_DIR,
                       env=env, check=True, capture_output=True, timeout=120)
        args = [sys.executable, str(WORKER_DIR / "scripts" / "seed_catalog.py"),
                "--tenant", tenant, "--device-type", "generic-env:1"]
        for node in nodes:
            args += ["--node", node]
        subprocess.run(args, cwd=WORKER_DIR, env=env, check=True, capture_output=True,
                       timeout=120)


class WorkerProcess:
    """El worker real (``python -m worker``) como subproceso."""

    def __init__(self, stack: BenchStack, tenant: str, client_id: str, log_path: Path,
                 subscription_mode: str = "exclusive") -> None:
        self.stack = stack
        self.client_id = client_id
        self.log_path = log_path
        self.env = os.environ | {
            "DATABASE_URL": stack.database_url,
            "BROKER_ID": "mosquitto-bench",
            "MQTT_HOST": "127.0.0.1",
            "MQTT_PORT": str(stack.mqtt_port),
            "MQTT_TLS": "false",
            "MQTT_CLIENT_ID": client_id,
            "MQTT_SHARED_GROUP": "ingesta",
            "MQTT_TENANT_FILTER": tenant,
            "MQTT_SESSION_EXPIRY_SECONDS": "604800",
            # ADR-009: en modo exclusivo las réplicas comparten la sesión MQTT.
            "MQTT_SUBSCRIPTION_MODE": subscription_mode,
            "MQTT_SESSION_CLIENT_ID": "bench-ingesta",
        }
        for var in ("MQTT_USERNAME", "MQTT_PASSWORD", "MQTT_CA_FILE"):
            self.env.pop(var, None)
        self.proc: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None
        self.starts = 0

    def _connected_events(self) -> int:
        with psycopg.connect(self.stack.database_url, connect_timeout=3) as conn:
            row = conn.execute(
                """SELECT count(*) FROM audit_events
                   WHERE event_type IN ('WORKER_CONNECTED', 'WORKER_STANDBY')
                     AND actor_id = %s""",
                (self.client_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def start(self, wait_ready: bool = True, timeout: float = 60) -> None:
        before = self._connected_events() if wait_ready else 0
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "ab")  # noqa: SIM115 - vive lo que el proceso
        # cwd sin .env: el worker solo lee el entorno de este proceso.
        self.proc = subprocess.Popen([sys.executable, "-m", "worker"], env=self.env,
                                     cwd=self.log_path.parent, stdout=self._log,
                                     stderr=subprocess.STDOUT)
        self.starts += 1
        if not wait_ready:
            return
        # Listo = SUBACK con QoS 1 de ambas suscripciones (evento WORKER_CONNECTED)
        # o, en modo exclusivo, réplica en reserva (WORKER_STANDBY).
        deadline = time.monotonic() + timeout
        while self._connected_events() <= before:
            if self.proc.poll() is not None:
                raise RuntimeError(f"El worker {self.client_id} salió con {self.proc.returncode}")
            if time.monotonic() > deadline:
                raise TimeoutError(f"El worker {self.client_id} no se suscribió a tiempo")
            time.sleep(0.2)

    def kill(self, sig: int = signal.SIGKILL) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.send_signal(sig)
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        if self._log is not None:
            self._log.close()
            self._log = None

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None
