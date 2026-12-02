"""Servicio completo contra PostgreSQL 16 y Mosquitto reales.

Aplica las migraciones del worker y de la API, crea un nodo simulado como lo haría la
API, ejecuta la reconciliación y comprueba con el validador del worker lo que llega al
broker: contrato v1, identidad, reinicio al cambiar la config, parada y ``reported_*``.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from simulator.config import Settings
from simulator.service import Service

REPO = Path(__file__).resolve().parents[2]
ADMIN_URL = os.environ.get(
    "IOT_TEST_PG_ADMIN_URL", "postgresql://iot_test:iot_test_only@127.0.0.1:55432/iot_test"
)
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["temperature_c"],
    "properties": {
        "temperature_c": {"type": ["number", "null"], "minimum": -273.15},
        "sensor_status": {"enum": ["OK", "READ_ERROR"]},
    },
}


def _skip(msg: str) -> None:
    if os.environ.get("IOT_TEST_REQUIRE_INFRA") == "1":
        pytest.fail(msg)
    pytest.skip(msg)


def _with_db(url: str, db: str, user: str | None = None, pw: str | None = None) -> str:
    p = urlsplit(url)
    netloc = p.netloc if user is None else f"{user}:{pw}@{p.netloc.rsplit('@', 1)[-1]}"
    return urlunsplit((p.scheme, netloc, f"/{db}", p.query, p.fragment))


@pytest.fixture(scope="module")
def database() -> Iterator[dict[str, str]]:
    alembic = pytest.importorskip("alembic.config")
    command = pytest.importorskip("alembic.command")
    try:
        with psycopg.connect(ADMIN_URL, connect_timeout=3):
            pass
    except Exception as exc:  # noqa: BLE001
        _skip(f"PostgreSQL de tests no disponible: {exc}")
    name = f"sim_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = _with_db(ADMIN_URL, name)
    try:
        for ini, var in ((REPO / "worker" / "alembic.ini", "DATABASE_URL"),
                         (REPO / "backend" / "alembic.ini", "IOT_API_MIGRATION_DATABASE_URL")):
            os.environ[var] = url
            cfg = alembic.Config(str(ini))
            cfg.set_main_option("script_location", str(ini.parent / "migrations"))
            command.upgrade(cfg, "head")
        with psycopg.connect(ADMIN_URL, autocommit=True) as c:
            c.execute(
                "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = "
                "'iot_sim_test_login') THEN CREATE ROLE iot_sim_test_login LOGIN PASSWORD "
                "'iot_sim_test_only' IN ROLE iot_simulator; END IF; END $$"
            )
        yield {"admin": url, "sim": _with_db(ADMIN_URL, name, "iot_sim_test_login",
                                             "iot_sim_test_only")}
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as c:
            c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                      "WHERE datname = %s AND pid <> pg_backend_pid()", (name,))
            c.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


@pytest.fixture
def broker(tmp_path: Path) -> Iterator[int]:
    binary = shutil.which("mosquitto") or "/usr/sbin/mosquitto"
    if not Path(binary).exists():
        _skip("mosquitto no está instalado")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    conf = tmp_path / "m.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
    proc = subprocess.Popen([binary, "-c", str(conf)], stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield port
    proc.terminate()
    proc.wait(5)


def _seed(admin_url: str, config: dict[str, Any]) -> tuple[str, str]:
    tenant, node = f"lab-{uuid.uuid4().hex[:6]}", f"sim-{uuid.uuid4().hex[:6]}"
    with psycopg.connect(admin_url, autocommit=True) as c:
        uid = c.execute("INSERT INTO users (email, password_hash) VALUES (%s, 'x') "
                        "RETURNING user_id", (f"{node}@example.org",)).fetchone()[0]  # type: ignore[index]
        c.execute("INSERT INTO tenants (tenant_id, name) VALUES (%s, 'Lab')", (tenant,))
        c.execute(
            "INSERT INTO device_types (device_type_id, version, data_schema, schema_sha256) "
            "VALUES ('generic-env', 1, %s, decode(repeat('00', 32), 'hex')) "
            "ON CONFLICT DO NOTHING",
            (json.dumps(SCHEMA),),
        )
        c.execute("INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version) "
                  "VALUES (%s, %s, 'generic-env', 1)", (node, tenant))
        c.execute(
            "INSERT INTO simulated_nodes (node_id, tenant_id, config, desired_state, created_by, "
            "updated_by) VALUES (%s, %s, %s, 'running', %s, %s)",
            (node, tenant, json.dumps(config), uid, uid),
        )
    return tenant, node


def test_reconciliacion_publica_contrato_valido(
    database: dict[str, str], broker: int, tmp_path: Path
) -> None:
    validator = pytest.importorskip("worker.contract.validator")
    registry_mod = pytest.importorskip("worker.contract.registry")
    from paho.mqtt import client as mqtt
    from paho.mqtt.enums import CallbackAPIVersion

    config = {
        "rate_hz": 5, "time_source": "ESTIMATED", "clock_offset_s": 2.5,
        "fields": [{"name": "temperature_c", "base": 21, "amplitude": 2, "period_s": 60,
                    "noise_sd": 0.1, "null_rate": 0.2}],
        "constants": {"sensor_status": "OK"},
        "gap_rate": 0.2, "firmware": "sim-test",
    }
    tenant, node_id = _seed(database["admin"], config)

    received: list[bytes] = []
    ready = threading.Event()
    sub = mqtt.Client(CallbackAPIVersion.VERSION2, client_id="sim-test-sub")
    sub.on_connect = lambda c, *a: (c.subscribe(f"iot/v1/{tenant}/#", qos=1), ready.set())
    sub.on_message = lambda c, u, m: received.append(m.payload)
    sub.connect("127.0.0.1", broker)
    sub.loop_start()
    assert ready.wait(5)

    settings = Settings.from_env({
        "SIM_DATABASE_URL": database["sim"], "SIM_MQTT_HOST": "127.0.0.1",
        "SIM_MQTT_PORT": str(broker), "SIM_MQTT_TLS": "false",
        "SIM_STATE_DIR": str(tmp_path / "estado"), "SIM_BENCH_DIR": str(REPO / "worker"),
    })
    service = Service(settings)
    try:
        with psycopg.connect(database["sim"], autocommit=True, row_factory=dict_row) as conn:
            service.reconcile(conn)
            time.sleep(3)
            service.reconcile(conn)
            row = conn.execute("SELECT * FROM simulated_nodes WHERE node_id = %s",
                               (node_id,)).fetchone()
            assert row is not None
            assert row["reported_state"] == "running" and row["reported_boot_counter"] == 0
            assert row["reported_published"] > 0

            # Cambiar la config (lo hace la API) = reinicio: nuevo boot_counter.
            with psycopg.connect(database["admin"], autocommit=True) as admin:
                admin.execute(
                    "UPDATE simulated_nodes SET config = %s, config_revision = 2 "
                    "WHERE node_id = %s",
                    (json.dumps({**config, "gap_rate": 0}), node_id),
                )
            service.reconcile(conn)
            time.sleep(1.5)
            assert service.running[node_id].boot_counter == 1

            with psycopg.connect(database["admin"], autocommit=True) as admin:
                admin.execute("UPDATE simulated_nodes SET desired_state = 'stopped' "
                              "WHERE node_id = %s", (node_id,))
            service.reconcile(conn)
            assert node_id not in service.running
            row = conn.execute("SELECT reported_state FROM simulated_nodes WHERE node_id = %s",
                               (node_id,)).fetchone()
            assert row is not None and row["reported_state"] == "stopped"
            # El rol del simulador no puede tocar la configuración.
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE simulated_nodes SET desired_state = 'running'")
    finally:
        service.stop_all()
        time.sleep(0.5)
        sub.loop_stop()

    info = registry_mod.NodeInfo(node_id=node_id, tenant_id=tenant, device_type_id="generic-env",
                                 device_type_version=1, status="active")
    registry = registry_mod.InMemoryRegistry([info], device_schemas={("generic-env", 1): SCHEMA})
    topic = f"iot/v1/{tenant}/{node_id}/telemetry"
    by_boot: dict[int, list[int]] = {}
    nulls = 0
    for payload in received:
        result: Any = validator.validate(topic, payload, registry)
        assert hasattr(result, "envelope"), result
        doc = json.loads(payload)
        assert doc["node"]["firmware"] == "sim-test"
        assert doc["data"]["sensor_status"] == "OK"
        nulls += doc["data"]["temperature_c"] is None
        by_boot.setdefault(result.identity.boot_counter, []).append(
            result.identity.sample_sequence)
    assert set(by_boot) == {0, 1}
    first = sorted(set(by_boot[0]))
    assert first[0] == 0 or first[0] <= 3  # con huecos, la primera puede faltar
    assert len(first) < first[-1] + 1  # hubo huecos (gap_rate 0.2)
    assert sorted(set(by_boot[1]))[0] == 0  # nuevo arranque sin huecos: desde 0
    assert nulls > 0
