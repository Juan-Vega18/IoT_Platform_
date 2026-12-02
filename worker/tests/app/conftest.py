"""Infraestructura aislada para probar el proceso real del worker."""

import os
import subprocess
import sys
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from paho.mqtt import client as mqtt
from psycopg import sql

from tests.migrations.conftest import DEFAULT_ADMIN_URL, WORKER_DIR, _db_url


def _unavailable(reason: str) -> None:
    if os.getenv("IOT_TEST_REQUIRE_INFRA") == "1":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


@pytest.fixture
def app_empty_database_url():
    admin_url = os.getenv("IOT_TEST_PG_ADMIN_URL", DEFAULT_ADMIN_URL)
    try:
        admin = psycopg.connect(admin_url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as error:
        _unavailable(f"PostgreSQL de integración no responde ({type(error).__name__})")

    with admin:
        name = f"t_{uuid4().hex}"
        database_url = _db_url(admin_url, name)
        identifier = sql.Identifier(name)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
        try:
            yield database_url
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(identifier))


@pytest.fixture
def app_database_url(app_empty_database_url):
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=WORKER_DIR,
        env=os.environ | {"DATABASE_URL": app_empty_database_url},
        check=True,
        timeout=30,
    )
    return app_empty_database_url


@pytest.fixture
def app_mqtt_address():
    return os.getenv("IOT_TEST_MQTT_HOST", "127.0.0.1"), int(
        os.getenv("IOT_TEST_MQTT_PORT", "18831")
    )


@pytest.fixture
def app_publisher(app_mqtt_address):
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id=f"pub-{uuid4().hex}", protocol=mqtt.MQTTv5
    )
    connected = Event()

    def on_connect(_client, _userdata, _flags, reason, _properties):
        if not reason.is_failure:
            connected.set()

    client.on_connect = on_connect
    try:
        client.connect(*app_mqtt_address)
    except OSError as error:
        _unavailable(f"Mosquitto no responde en {app_mqtt_address} ({type(error).__name__})")
    client.loop_start()
    try:
        if not connected.wait(5):
            _unavailable(f"Mosquitto no aceptó la conexión en {app_mqtt_address}")
        yield client
    finally:
        client.disconnect()
        client.loop_stop()
