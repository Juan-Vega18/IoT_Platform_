"""Regresiones de configuración, arranque y admisión tras SIGTERM."""

import signal
import socket
import subprocess
import sys
from threading import Event
from unittest.mock import Mock

import pytest
from paho.mqtt import client as mqtt
from pydantic import ValidationError

from tests.mqtt.test_client import connect, receive
from worker.config import Settings
from worker.mqtt.client import IngestClient


def _env(database_url, **overrides):
    return {
        "DATABASE_URL": database_url,
        "BROKER_ID": "mosquitto-test",
        "MQTT_HOST": "localhost",
        "MQTT_CLIENT_ID": "worker-test-startup",
        **overrides,
    }


def _run_worker(env, cwd, *args):
    return subprocess.run(
        [sys.executable, "-m", "worker", *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=9,
    )


def test_postgresql_inaccesible_sale_con_codigo_1(tmp_path):
    password = "s3cr3t-db-test-pw"
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
        env = _env(f"postgresql://iot:{password}@127.0.0.1:{port}/iot_test")
        result = _run_worker(env, tmp_path)

    assert result.returncode == 1
    assert "No se pudo comprobar PostgreSQL al arrancar" in result.stderr
    assert password not in result.stderr


@pytest.mark.integration
def test_postgresql_sin_migrar_sale_con_codigo_1(app_empty_database_url, tmp_path):
    result = _run_worker(_env(app_empty_database_url), tmp_path)

    assert result.returncode == 1
    assert "Falta la tabla raw_messages" in result.stderr


@pytest.mark.parametrize(
    "host",
    ["mqtts://user:s3cr3t-test-pw@host", "u@host", "host/path", "host name", "user:password"],
)
def test_mqtt_host_invalido_no_aparece_en_error(host):
    with pytest.raises(ValidationError, match="MQTT_HOST") as error:
        Settings(
            _env_file=None,
            mqtt_host=host,
            mqtt_tls=True,
            mqtt_client_id="worker-test",
            broker_id="mosquitto-test",
            database_url="postgresql://127.0.0.1/iot_test",
        )
    assert host not in str(error.value)


def test_mqtt_host_con_credenciales_sale_con_codigo_2_sin_exponerlas(tmp_path):
    env = _env(
        "postgresql://127.0.0.1/iot_test",
        MQTT_HOST="mqtts://user:s3cr3t-test-pw@host",
        MQTT_TLS="true",
    )
    result = _run_worker(env, tmp_path, "--check-config")

    assert result.returncode == 2
    assert "MQTT_HOST" in result.stderr
    assert "s3cr3t-test-pw" not in result.stderr


def test_sigterm_detiene_la_admision_antes_de_stop(monkeypatch):
    transport = Mock(spec=mqtt.Client)
    transport.loop_start.return_value = mqtt.MQTT_ERR_SUCCESS
    transport.subscribe.return_value = (mqtt.MQTT_ERR_SUCCESS, 1)
    transport.ack.return_value = mqtt.MQTT_ERR_SUCCESS
    transport.socket.return_value = None
    monkeypatch.setattr("worker.mqtt.client._NetworkClient", Mock(return_value=transport))
    entered, release = Event(), Event()

    def handle(_message):
        entered.set()
        assert release.wait(3)

    handler = Mock(handle=Mock(side_effect=handle))
    settings = Settings(
        _env_file=None,
        mqtt_host="localhost",
        mqtt_client_id="worker-test-sigterm",
        broker_id="mosquitto-test",
        database_url="postgresql://127.0.0.1/iot_test",
    )
    ingest = IngestClient(settings, handler)
    start = ingest.start

    def start_with_pending_message():
        start()
        try:
            connect(transport)
            receive(transport, 1)
            assert entered.wait(3)
            receive(transport, 2)
            processor = ingest._processor
            assert processor is not None and processor.daemon
            signal.raise_signal(signal.SIGTERM)
            release.set()
            processor.join(3)
            assert not processor.is_alive()
        finally:
            release.set()

    monkeypatch.setattr(ingest, "start", start_with_pending_message)
    ingest.run_forever()

    assert [call.args[0].mid for call in handler.handle.call_args_list] == [1]
    transport.ack.assert_called_once_with(1, 1)
