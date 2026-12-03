"""Verifica el arranque real, la evidencia persistida y la reanudación de MQTT."""

import json
import os
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from time import monotonic
from uuid import uuid4

import psycopg
import pytest
import rfc8785

from tests.migrations.conftest import WORKER_DIR
from tests.mqtt.support import wait_for
from worker.contract.schemas import bundled_device_type_schemas


@contextmanager
def _running_worker(env, cwd):
    with subprocess.Popen([sys.executable, "-m", "worker"], cwd=cwd, env=env) as process:
        try:
            yield process
            assert process.poll() is None, "El worker terminó antes de recibir SIGTERM"
        finally:
            if process.poll() is None:
                started = monotonic()
                process.terminate()
                try:
                    process.wait(timeout=9)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    pytest.fail("El worker no terminó a tiempo después de SIGTERM")
                assert monotonic() - started < 10
            assert process.returncode == 0, "El worker debe salir con código 0 tras SIGTERM"


def _wait_worker(process, condition, description):
    wait_for(lambda: process.poll() is not None or condition(), description)
    assert process.poll() is None, f"El worker terminó antes de {description}"


def _publish(client, messages):
    pending = [client.publish(topic, payload, qos=1) for topic, payload in messages]
    for item in pending:
        item.wait_for_publish(timeout=5)
        assert item.is_published(), f"Mosquitto no confirmó la publicación {item.mid}"


def _payload(node, sequence=None, temperature=23.5):
    kind = "status" if sequence is None else "telemetry"
    envelope = {
        "schema_version": "1.0",
        "message_type": kind,
        "node": {"id": node, "boot_counter": 1},
        "device_type": {"id": "generic-env", "version": 1},
        "delivery": {"type": "LIVE"},
        "data": {"online": True} if sequence is None else {"temperature_c": temperature},
    }
    if sequence is not None:
        envelope["sampling"] = {"sample_sequence": sequence}
        envelope["time"] = {"source": "NONE", "uptime_ms": sequence * 1000}
    return json.dumps(envelope, indent=2).encode() + b"\n"


def _worker_env(database_url, address=("127.0.0.1", 18831)):
    tenant, client_id, group = (f"{prefix}-{uuid4().hex}" for prefix in ("t", "w", "g"))
    host, port = address
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("MQTT_", "DB_")) and key != "PGOPTIONS"
    }
    env.update(
        DATABASE_URL=database_url,
        BROKER_ID="mosquitto-test",
        MAX_PAYLOAD_BYTES="16384",
        MQTT_HOST=host,
        MQTT_PORT=str(port),
        MQTT_TLS="false",
        MQTT_CLIENT_ID=client_id,
        MQTT_SHARED_GROUP=group,
        MQTT_TENANT_FILTER=tenant,
        MQTT_SESSION_EXPIRY_SECONDS="120",
    )
    return env


def _seed_command(tenant, node):
    return [
        sys.executable,
        str(WORKER_DIR / "scripts" / "seed_catalog.py"),
        "--tenant",
        tenant,
        "--node",
        node,
        "--device-type",
        "generic-env:1",
    ]


@pytest.mark.integration
def test_worker_ingesta_y_reanuda_sesion(
    app_database_url, app_mqtt_address, app_publisher, tmp_path
):
    env = _worker_env(app_database_url, app_mqtt_address)
    tenant, client_id = env["MQTT_TENANT_FILTER"], env["MQTT_CLIENT_ID"]
    node = f"n-{uuid4().hex}"
    seed = _seed_command(tenant, node)
    for _ in range(2):
        subprocess.run(seed, cwd=tmp_path, env=env, check=True, timeout=10)
    env["PGOPTIONS"] = "-c role=iot_worker"

    base_topic = f"iot/v1/{tenant}/{node}"
    telemetry, status = f"{base_topic}/telemetry", f"{base_topic}/status"
    samples = [(telemetry, _payload(node, sequence)) for sequence in range(100)]
    invalid_json = b' { "truncado":'
    invalid_data = _payload(node, 100, temperature=-300)
    messages = (
        samples
        + samples[:10]
        + [
            (telemetry, invalid_json),
            (telemetry, invalid_data),
            (status, _payload(node)),
        ]
    )
    offline = [(telemetry, _payload(node, sequence)) for sequence in range(100, 150)]

    with psycopg.connect(app_database_url, autocommit=True) as db:
        schemas = db.execute(
            "SELECT device_type_id, version, data_schema, schema_sha256 FROM device_types"
        ).fetchall()
        bundled = bundled_device_type_schemas()
        assert {(name, version) for name, version, _, _ in schemas} == set(bundled)
        for name, version, schema, digest in schemas:
            assert schema == bundled[name, version]
            assert digest == sha256(rfc8785.dumps(schema)).digest()

        def events(event_type):
            return [
                details
                for (details,) in db.execute(
                    """SELECT details FROM audit_events
                       WHERE actor_type = 'worker' AND actor_id = %s AND event_type = %s
                       ORDER BY audit_event_id""",
                    (client_id, event_type),
                )
            ]

        def sequences():
            return [
                seq
                for (seq,) in db.execute(
                    "SELECT sample_sequence FROM observations WHERE node_id = %s ORDER BY 1",
                    (node,),
                )
            ]

        with _running_worker(env, tmp_path) as process:
            _wait_worker(process, lambda: events("WORKER_CONNECTED"), "registrar WORKER_CONNECTED")
            _publish(app_publisher, messages)
            _wait_worker(
                process,
                lambda: db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] >= 113,
                "persistir las 113 recepciones",
            )
            rows = db.execute(
                """SELECT topic, payload, payload_sha256, validation_status, rejection_code,
                          classification, observation_id, receiver_id, broker_id, mqtt_qos
                   FROM raw_messages"""
            ).fetchall()
            assert sequences() == list(range(100))
            assert len(rows) == 113
            assert all(row[7:] == (client_id, "mosquitto-test", 1) for row in rows)
            assert Counter(row[:3] for row in rows) == Counter(
                (topic, payload, sha256(payload).digest()) for topic, payload in messages
            )
            assert sum(row[5] == "DUPLICATED" for row in rows) == 10
            assert [row[4] for row in rows if row[3] == "REJECTED" and row[1] == invalid_json] == [
                "INVALID_JSON"
            ]
            assert [row[4] for row in rows if row[3] == "REJECTED" and row[1] == invalid_data] == [
                "DATA_SCHEMA_INVALID"
            ]
            assert [(row[3], row[6]) for row in rows if row[0] == status] == [("ACCEPTED", None)]
            assert events("WORKER_CONNECTED") == [
                {
                    "receiver_id": client_id,
                    "broker_id": "mosquitto-test",
                    "reason_code": "Success",
                    "session_present": False,
                }
            ]
        [disconnected] = events("WORKER_DISCONNECTED")
        assert disconnected["receiver_id"] == client_id
        assert disconnected["broker_id"] == "mosquitto-test"
        assert disconnected["reason_code"]

        _publish(app_publisher, offline)
        assert sequences() == list(range(100))
        with _running_worker(env, tmp_path) as process:
            _wait_worker(
                process, lambda: len(events("WORKER_CONNECTED")) >= 2, "reanudar la sesión MQTT"
            )
            assert events("WORKER_CONNECTED")[-1]["session_present"] is True
            _wait_worker(process, lambda: len(sequences()) == 150, "recuperar la cola MQTT")
            assert sequences() == list(range(150))
            resumed = db.execute(
                """SELECT raw.topic, raw.payload, raw.payload_sha256
                   FROM observations AS obs
                   JOIN raw_messages AS raw ON raw.raw_message_id = obs.first_raw_message_id
                   WHERE obs.node_id = %s AND obs.sample_sequence >= 100""",
                (node,),
            ).fetchall()
            assert Counter(resumed) == Counter(
                (topic, payload, sha256(payload).digest()) for topic, payload in offline
            )


@pytest.mark.integration
@pytest.mark.parametrize(
    "timeout_settings",
    [{}, {"DB_LOCK_TIMEOUT_MS": "300"}, {"DB_STATEMENT_TIMEOUT_MS": "300"}],
    ids=["sigterm", "lock_timeout", "statement_timeout"],
)
def test_insert_bloqueado_se_reentrega(
    app_database_url, app_mqtt_address, app_publisher, tmp_path, timeout_settings
):
    env = _worker_env(app_database_url, app_mqtt_address) | timeout_settings
    tenant, client_id = env["MQTT_TENANT_FILTER"], env["MQTT_CLIENT_ID"]
    node = f"n-{uuid4().hex}"
    subprocess.run(_seed_command(tenant, node), cwd=tmp_path, env=env, check=True, timeout=10)
    topic = f"iot/v1/{tenant}/{node}/telemetry"
    payload = _payload(node, 0)

    with (
        psycopg.connect(app_database_url, autocommit=True) as db,
        psycopg.connect(app_database_url) as blocker,
    ):
        def audited(event):
            return db.execute(
                "SELECT count(*) FROM audit_events WHERE actor_id = %s AND event_type = %s",
                (client_id, event),
            ).fetchone()[0]

        def received():
            return db.execute("SELECT payload, mqtt_dup FROM raw_messages").fetchall()

        blocker.execute("LOCK TABLE raw_messages IN SHARE MODE")
        with _running_worker(env, tmp_path) as process:
            _wait_worker(process, lambda: audited("WORKER_CONNECTED"), "conectarse a MQTT")
            _publish(app_publisher, [(topic, payload)])
            if timeout_settings:
                _wait_worker(
                    process, lambda: audited("WORKER_DISCONNECTED"), "reconectar tras el timeout"
                )
                assert received() == []
                blocker.rollback()
                _wait_worker(process, received, "guardar el PUBLISH reenviado en la misma sesión")
            else:
                _wait_worker(
                    process,
                    lambda: db.execute(
                        """SELECT EXISTS (
                            SELECT 1 FROM pg_stat_activity
                            WHERE %s = ANY(pg_blocking_pids(pid))
                              AND query LIKE '%%INSERT INTO raw_messages%%'
                        )""",
                        (blocker.info.backend_pid,),
                    ).fetchone()[0],
                    "confirmar que el INSERT espera al candado",
                )
        if not timeout_settings:
            assert received() == []
            blocker.rollback()
            with _running_worker(env, tmp_path) as process:
                _wait_worker(process, received, "recibir otra vez el PUBLISH después de SIGTERM")
        assert received() == [(payload, True)]


@pytest.mark.integration
def test_seed_rechaza_un_esquema_publicado_con_otro_hash(app_database_url, tmp_path):
    env = _worker_env(app_database_url)
    tenant = env["MQTT_TENANT_FILTER"]
    node = f"n-{uuid4().hex}"
    digest = sha256(b"{}").digest()
    with psycopg.connect(app_database_url, autocommit=True) as db:
        db.execute(
            """INSERT INTO device_types (device_type_id, version, data_schema, schema_sha256)
               VALUES ('generic-env', 1, '{}', %s)""",
            (digest,),
        )
        result = subprocess.run(
            _seed_command(tenant, node),
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode != 0
        assert "generic-env:1" in result.stderr
        assert "Una versión publicada es inmutable" in result.stderr
        assert db.execute("SELECT schema_sha256 FROM device_types").fetchall() == [(digest,)]
        assert db.execute("SELECT node_id FROM nodes").fetchall() == []
        assert db.execute("SELECT tenant_id FROM tenants").fetchall() == []
