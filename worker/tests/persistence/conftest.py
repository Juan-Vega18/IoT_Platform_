"""PostgreSQL real, con una base privada migrada por sesión de pruebas."""

import json
import os
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from tests.migrations.conftest import DEFAULT_ADMIN_URL, _alembic_config, _db_url
from worker.contract.schemas import bundled_device_type_schemas
from worker.mqtt.types import ReceivedMessage
from worker.persistence.registry_pg import PgRegistry
from worker.persistence.repository import IngestRepository


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    admin_url = os.environ.get("IOT_TEST_PG_ADMIN_URL", DEFAULT_ADMIN_URL)
    try:
        admin = psycopg.connect(admin_url, connect_timeout=3, autocommit=True)
    except psycopg.OperationalError as exc:
        reason = f"PostgreSQL de integración no disponible ({type(exc).__name__})"
        if os.environ.get("IOT_TEST_REQUIRE_INFRA") == "1":
            pytest.fail(reason, pytrace=False)
        pytest.skip(reason)

    with admin:
        name = f"t_{uuid4().hex}"
        url = _db_url(admin_url, name)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with pytest.MonkeyPatch.context() as env:
                env.setenv("DATABASE_URL", url)
                command.upgrade(_alembic_config(url), "head")
            with psycopg.connect(url) as conn:
                schema = bundled_device_type_schemas()["generic-env", 1]
                conn.execute("INSERT INTO tenants (tenant_id, name) VALUES ('lab-a','Lab A')")
                conn.execute(
                    """INSERT INTO device_types
                       (device_type_id, version, data_schema, schema_sha256)
                       VALUES ('generic-env',1,%s,%s)""",
                    (Jsonb(schema), sha256(json.dumps(schema).encode()).digest()),
                )
                conn.execute(
                    """INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version)
                       VALUES ('node-001','lab-a','generic-env',1)"""
                )
            yield url
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url, autocommit=True) as conn:
        # TRUNCATE está prohibido por trigger (ADR-006); solo en tests, el
        # superusuario desactiva los triggers en su sesión para limpiar.
        conn.execute("SET session_replication_role = replica")
        conn.execute("TRUNCATE raw_messages, observations, node_state, audit_events")
        conn.execute("SET session_replication_role = DEFAULT")
        yield conn


@pytest.fixture
def worker_dsn(database_url):
    return make_conninfo(
        database_url, options="-c role=iot_worker", application_name="prueba-ingesta"
    )


@pytest.fixture
def registry(worker_dsn):
    return PgRegistry(lambda: psycopg.connect(worker_dsn))


@pytest.fixture
def repo(db, worker_dsn, registry):
    with closing(
        IngestRepository(worker_dsn, registry, receiver_id="worker-1", broker_id="broker-a")
    ) as repository:
        yield repository


@pytest.fixture
def message():
    def make(seq=0, *, boot=5, delivery="LIVE", node="node-001", temp=20, status=False):
        kind = "status" if status else "telemetry"
        envelope = {
            "schema_version": "1.0",
            "message_type": kind,
            "node": {"id": node, "boot_counter": boot},
            "device_type": {"id": "generic-env", "version": 1},
            "delivery": {"type": delivery},
            "data": {"online": False} if status else {"temperature_c": temp},
        }
        if not status:
            envelope["sampling"] = {"sample_sequence": seq}
            envelope["time"] = {
                "source": "NTP",
                "device_utc": "2026-12-02T12:00:00.030Z",
                "uptime_ms": 345,
                "uncertainty_ms": 3.5,
            }
        return ReceivedMessage(
            topic=f"iot/v1/lab-a/{node}/{kind}",
            payload=json.dumps(envelope).encode(),
            server_received_at=datetime.now(UTC),
            qos=1,
            retain=status,
            dup=False,
            mid=1,
            receiver_id="worker-1",
            broker_id="broker-a",
        )

    return make
