"""Pruebas de integración del endurecimiento del esquema (ADR-006)."""

from __future__ import annotations

from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from .conftest import run_downgrade, run_upgrade
from .test_0001_esquema_inicial import _seed_catalog

pytestmark = pytest.mark.integration

_INITIAL_REVISION = "0001_esquema_inicial"
_HARDENED_REVISION = "0002_endurecer_inmutabilidad"


@pytest.mark.parametrize("as_owner", [False, True], ids=["superusuario", "dueño"])
@pytest.mark.parametrize("table", ["raw_messages", "observations", "audit_events", "device_types"])
def test_truncate_falla(temp_db: tuple[str, str, str], as_owner: bool, table: str) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url, _HARDENED_REVISION)

    table_name = sql.Identifier(table)
    with psycopg.connect(db_url) as conn, conn.transaction():
        if as_owner:
            conn.execute("SET LOCAL ROLE iot_migrator")

        # RESTRICT comprueba las claves foráneas antes de ejecutar los triggers.
        error = (
            psycopg.errors.RaiseException
            if table == "audit_events"
            else psycopg.errors.FeatureNotSupported
        )
        with pytest.raises(error), conn.transaction():
            conn.execute(sql.SQL("TRUNCATE {}").format(table_name))

        # CASCADE permite comprobar que dispara el trigger de la tabla solicitada.
        with (
            pytest.raises(psycopg.errors.RaiseException, match=f"^{table} es solo de inserción"),
            conn.transaction(),
        ):
            conn.execute(sql.SQL("TRUNCATE {} CASCADE").format(table_name))


@pytest.mark.parametrize("role", ["iot_worker", "iot_api"])
def test_roles_de_aplicacion_no_pueden_desactivar_triggers(
    temp_db: tuple[str, str, str], role: str
) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url, _HARDENED_REVISION)

    with psycopg.connect(db_url) as conn, conn.transaction():
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("ALTER TABLE raw_messages DISABLE TRIGGER USER")


def test_worker_inserta_con_tiempos_de_postgresql(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url, _HARDENED_REVISION)
    client_time = datetime(2000, 1, 1, tzinfo=UTC)
    received_at = datetime(2001, 1, 1, tzinfo=UTC)

    with psycopg.connect(db_url, row_factory=dict_row) as conn:
        _seed_catalog(conn)
        with conn.transaction():
            conn.execute("SET LOCAL ROLE iot_worker")
            before = conn.execute("SELECT clock_timestamp() AS time").fetchone()
            raw = conn.execute(
                """
                INSERT INTO raw_messages (
                    server_received_at, persisted_at, receiver_id, broker_id, topic,
                    mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                    validation_status, node_id, boot_counter, sample_sequence, classification
                ) VALUES (
                    %s, %s, 'worker-test', 'broker-test', 'topic-test',
                    1, false, false, '{}'::bytea, sha256('{}'::bytea), 2,
                    'ACCEPTED', 'node-001', 0, 0, 'NEW'
                ) RETURNING raw_message_id, server_received_at, persisted_at
                """,
                (received_at, client_time),
            ).fetchone()
            assert raw is not None
            observation = conn.execute(
                """
                INSERT INTO observations (
                    node_id, boot_counter, sample_sequence, first_raw_message_id,
                    device_type_id, device_type_version, schema_version, delivery_type,
                    time_source, time_quality, server_received_at, persisted_at,
                    observation_sha256, data
                ) VALUES (
                    'node-001', 0, 0, %s, 'generic-env', 1, '1', 'LIVE',
                    'NONE', 'NO_DEVICE_TIME', %s, %s, sha256('{}'::bytea), '{}'
                ) RETURNING observation_id, server_received_at, persisted_at
                """,
                (raw["raw_message_id"], received_at, client_time),
            ).fetchone()
            assert observation is not None
            conn.execute(
                """
                INSERT INTO audit_events (occurred_at, actor_type, actor_id, event_type, severity)
                VALUES (%s, 'worker', 'worker-test', 'TEST_RELOJ', 'INFO')
                """,
                (client_time,),
            )
            after = conn.execute("SELECT clock_timestamp() AS time").fetchone()

            for table in ("tenants", "device_types", "nodes"):
                catalog = sql.SQL("SELECT 1 FROM {}").format(sql.Identifier(table))
                assert conn.execute(catalog).rowcount == 1
            assert conn.execute(
                """INSERT INTO node_state (node_id, last_seen_at, last_boot_counter,
                                           last_sample_sequence, last_observation_id)
                   VALUES ('node-001', %s, 0, 0, %s)""",
                (received_at, observation["observation_id"]),
            ).rowcount == 1
            assert conn.execute("UPDATE node_state SET last_seen_at = now()").rowcount == 1
            link_args = (observation["observation_id"], raw["raw_message_id"])
            link_sql = "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s"
            assert conn.execute(link_sql, link_args).rowcount == 1
            with (
                pytest.raises(psycopg.errors.RaiseException, match="fijar observation_id una vez"),
                conn.transaction(),
            ):
                conn.execute(link_sql, link_args)

        # iot_worker puede insertar eventos, pero la lectura corresponde a otro rol.
        audit = conn.execute(
            "SELECT occurred_at FROM audit_events WHERE event_type = 'TEST_RELOJ'"
        ).fetchone()
        assert before is not None and after is not None and audit is not None
        assert before["time"] <= raw["persisted_at"] <= after["time"]
        assert before["time"] <= observation["persisted_at"] <= after["time"]
        assert before["time"] <= audit["occurred_at"] <= after["time"]
        assert raw["server_received_at"] == observation["server_received_at"] == received_at


def _schema_state(db_url: str) -> tuple[str, dict[str, str], set[str]]:
    with psycopg.connect(db_url) as conn:
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision is not None
        owners = conn.execute(
            """
            SELECT c.relname, pg_get_userbyid(c.relowner)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v', 'S')
            UNION ALL
            SELECT p.proname, pg_get_userbyid(p.proowner)
            FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
            """
        ).fetchall()
        triggers = conn.execute(
            """
            SELECT pg_get_triggerdef(t.oid)
            FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND NOT t.tgisinternal
            """
        ).fetchall()
        return revision[0], dict(owners), {definition for (definition,) in triggers}


def test_propiedad_y_ciclo_de_revisiones(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url, _INITIAL_REVISION)
    initial = _schema_state(db_url)

    run_upgrade(db_url, _HARDENED_REVISION)
    hardened = _schema_state(db_url)
    revision, owners, triggers = hardened
    assert revision == _HARDENED_REVISION
    assert owners == dict.fromkeys(
        initial[1].keys() | {"set_persisted_at", "set_occurred_at"}, "iot_migrator"
    )
    assert initial[2] < triggers
    assert len(triggers - initial[2]) == 7

    run_downgrade(db_url, _INITIAL_REVISION)
    assert _schema_state(db_url) == initial

    run_upgrade(db_url, _HARDENED_REVISION)
    assert _schema_state(db_url) == hardened
