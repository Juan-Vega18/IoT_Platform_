"""Configuración del servicio por variables de entorno. Nunca se imprimen secretos."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path


def _is_local(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Settings:
    database_url: str
    mqtt_host: str
    mqtt_port: int
    mqtt_tls: bool
    mqtt_username: str | None
    mqtt_password: str | None
    mqtt_ca_file: str | None
    state_dir: Path
    bench_dir: Path
    poll_s: float
    max_nodes: int

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = dict(os.environ if env is None else env)
        url = e.get("SIM_DATABASE_URL", "").strip()
        if not url:
            raise SystemExit("Define SIM_DATABASE_URL (login miembro de iot_simulator)")
        host = e.get("SIM_MQTT_HOST", "127.0.0.1")
        tls = e.get("SIM_MQTT_TLS", "true").lower() in {"1", "true", "yes"}
        # Misma regla que el worker (ADR-002 §1): MQTT sin TLS solo contra el propio equipo.
        if not tls and not _is_local(host):
            raise SystemExit("SIM_MQTT_TLS=false solo se admite con un broker en localhost")
        default_bench = Path(__file__).resolve().parents[3] / "worker"
        return cls(
            database_url=url,
            mqtt_host=host,
            mqtt_port=int(e.get("SIM_MQTT_PORT", "8883" if tls else "1883")),
            mqtt_tls=tls,
            mqtt_username=e.get("SIM_MQTT_USERNAME") or None,
            mqtt_password=e.get("SIM_MQTT_PASSWORD") or None,
            mqtt_ca_file=e.get("SIM_MQTT_CA_FILE") or None,
            state_dir=Path(e.get("SIM_STATE_DIR", "/var/lib/iot-simulator")),
            bench_dir=Path(e.get("SIM_BENCH_DIR", str(default_bench))),
            poll_s=float(e.get("SIM_POLL_S", "2")),
            max_nodes=int(e.get("SIM_MAX_NODES", "50")),
        )
