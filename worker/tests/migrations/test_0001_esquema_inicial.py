"""Pruebas de integración de la migración inicial (ADR-004)."""

# ruff: noqa: E501, SIM117

from __future__ import annotations

import hashlib
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from .conftest import run_downgrade, run_upgrade

pytestmark = pytest.mark.integration


def _connect(db_url: str, **kwargs: Any) -> psycopg.Connection[Any]:
    kwargs.setdefault("autocommit", False)
    return psycopg.connect(db_url, row_factory=dict_row, **kwargs)


def _fetch_all(conn: psycopg.Connection[Any], query: str, *args: Any) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(query, args or None)
        return list(cur.fetchall())


def _fetch_one(conn: psycopg.Connection[Any], query: str, *args: Any) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(query, args or None)
        row = cur.fetchone()
        return dict(row) if row is not None else None


def _seed_catalog(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    """Inserta tenant, device_type y nodo mínimos para pruebas."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO tenants (tenant_id, name) VALUES (%s, %s)",
            ("tenant-test", "Tenant Test"),
        )
        schema = b"{}"
        cur.execute(
            """
            INSERT INTO device_types (device_type_id, version, data_schema, schema_sha256, description)
            VALUES (%s, %s, %s::jsonb, %s, %s)
            """,
            ("generic-env", 1, schema.decode(), hashlib.sha256(schema).digest(), "Test"),
        )
        cur.execute(
            """
            INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version)
            VALUES (%s, %s, %s, %s)
            """,
            ("node-001", "tenant-test", "generic-env", 1),
        )
    conn.commit()
    return {
        "tenant_id": "tenant-test",
        "device_type_id": "generic-env",
        "device_type_version": 1,
        "node_id": "node-001",
    }


def _insert_raw_message(
    conn: psycopg.Connection[Any],
    *,
    node_id: str | None = "node-001",
    boot_counter: int | None = 0,
    sample_sequence: int | None = 0,
    payload: bytes = b"{}",
    validation_status: str = "ACCEPTED",
    rejection_code: str | None = None,
    classification: str | None = "NEW",
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw_messages (
                server_received_at, receiver_id, broker_id, topic,
                mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                validation_status, rejection_code, rejection_detail,
                node_id, boot_counter, sample_sequence, classification
            ) VALUES (
                clock_timestamp(), 'worker-test-1', 'mosquitto-test', 'iot/v1/tenant-test/node-001/telemetry',
                1, false, false, %s, %s, %s,
                %s, %s, NULL,
                %s, %s, %s, %s
            ) RETURNING raw_message_id
            """,
            (
                payload,
                hashlib.sha256(payload).digest(),
                len(payload),
                validation_status,
                rejection_code,
                node_id,
                boot_counter,
                sample_sequence,
                classification,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return int(row["raw_message_id"])


def _insert_observation(
    conn: psycopg.Connection[Any],
    *,
    raw_message_id: int,
    node_id: str = "node-001",
    boot_counter: int = 0,
    sample_sequence: int = 0,
    data: str = "{}",
) -> int:
    obs_sha = hashlib.sha256(f"{node_id}:{boot_counter}:{sample_sequence}:{data}".encode()).digest()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO observations (
                node_id, boot_counter, sample_sequence, first_raw_message_id,
                device_type_id, device_type_version, schema_version, delivery_type,
                time_source, time_quality, device_utc_raw, device_utc,
                device_uptime_ms, time_uncertainty_ms, server_received_at,
                observation_sha256, data
            ) VALUES (
                %s, %s, %s, %s,
                'generic-env', 1, '1', 'LIVE',
                'NTP', 'SYNCED', '2026-12-02T18:00:00Z', '2026-12-02T18:00:00Z'::timestamptz,
                1000, 10.0, clock_timestamp(),
                %s, %s::jsonb
            ) RETURNING observation_id
            """,
            (node_id, boot_counter, sample_sequence, raw_message_id, obs_sha, data),
        )
        row = cur.fetchone()
        assert row is not None
        obs_id = int(row["observation_id"])
        cur.execute(
            "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s",
            (obs_id, raw_message_id),
        )
    return obs_id


def _create_accepted_observation(
    conn: psycopg.Connection[Any],
    *,
    node_id: str = "node-001",
    boot_counter: int = 0,
    sample_sequence: int = 0,
) -> tuple[int, int]:
    raw_id = _insert_raw_message(
        conn,
        node_id=node_id,
        boot_counter=boot_counter,
        sample_sequence=sample_sequence,
        classification="NEW",
    )
    obs_id = _insert_observation(
        conn,
        raw_message_id=raw_id,
        node_id=node_id,
        boot_counter=boot_counter,
        sample_sequence=sample_sequence,
    )
    conn.commit()
    return raw_id, obs_id


def _object_names(conn: psycopg.Connection[Any], kind: str) -> set[str]:
    queries = {
        "tables": """
            SELECT table_name AS name FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
        """,
        "views": """
            SELECT table_name AS name FROM information_schema.views
            WHERE table_schema = 'public'
        """,
        "functions": """
            SELECT p.proname AS name
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND p.prokind = 'f'
        """,
        "triggers": """
            SELECT t.tgname AS name
            FROM pg_trigger t
            JOIN pg_class c ON c.oid = t.tgrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND NOT t.tgisinternal
        """,
    }
    rows = _fetch_all(conn, queries[kind])
    return {str(r["name"]) for r in rows}


def test_upgrade_downgrade_upgrade(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    for _ in range(2):
        run_upgrade(db_url)
        with _connect(db_url) as conn:
            assert "observations" in _object_names(conn, "tables")

        run_downgrade(db_url)
        with _connect(db_url) as conn:
            assert _object_names(conn, "tables") == {"alembic_version"}
            assert _fetch_all(conn, "SELECT version_num FROM alembic_version") == []
            assert _object_names(conn, "views") == set()
            assert _object_names(conn, "functions") == set()
            assert _object_names(conn, "triggers") == set()

    # Los roles siguen existiendo a nivel de clúster; el siguiente upgrade los reutiliza.
    run_upgrade(db_url)
    with _connect(db_url) as conn:
        assert "observations" in _object_names(conn, "tables")


def test_estructura_y_checks(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url)

    with _connect(db_url) as conn:
        tables = _object_names(conn, "tables")
        expected_tables = {
            "tenants",
            "users",
            "tenant_members",
            "device_types",
            "nodes",
            "raw_messages",
            "observations",
            "node_state",
            "audit_events",
        }
        assert expected_tables.issubset(tables)
        assert "missing_sequences" in _object_names(conn, "views")

        # UNIQUE (node_id, boot_counter, sample_sequence)
        uniques = _fetch_all(
            conn,
            """
            SELECT conname, pg_get_constraintdef(c.oid) AS def
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            WHERE t.relname = 'observations' AND c.contype = 'u'
            """,
        )
        defs = [u["def"] for u in uniques]
        assert "UNIQUE (node_id, boot_counter, sample_sequence)" in defs

        _seed_catalog(conn)

        # CHECK REJECTED ⇔ rejection_code
        with pytest.raises(psycopg.Error), conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        INSERT INTO raw_messages (
                            server_received_at, receiver_id, broker_id, topic,
                            mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                            validation_status, rejection_code, classification
                        ) VALUES (
                            clock_timestamp(), 'w', 'b', 't', 1, false, false, %s, %s, 2,
                            'REJECTED', NULL, NULL
                        )
                        """,
                (b"{}", hashlib.sha256(b"{}").digest()),
            )

        # CHECK ACCEPTED ⇔ classification
        with pytest.raises(psycopg.Error), conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        INSERT INTO raw_messages (
                            server_received_at, receiver_id, broker_id, topic,
                            mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                            validation_status, rejection_code, classification
                        ) VALUES (
                            clock_timestamp(), 'w', 'b', 't', 1, false, false, %s, %s, 2,
                            'ACCEPTED', NULL, NULL
                        )
                        """,
                (b"{}", hashlib.sha256(b"{}").digest()),
            )


def test_inmutabilidad(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url)

    with _connect(db_url) as conn:
        _seed_catalog(conn)
        raw_id, obs_id = _create_accepted_observation(conn, sample_sequence=1)

        # observations: UPDATE y DELETE fallan
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("UPDATE observations SET schema_version = '2' WHERE observation_id = %s", (obs_id,))
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute("DELETE FROM observations WHERE observation_id = %s", (obs_id,))

        # audit_events: inmutable
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_events (actor_type, actor_id, event_type, severity, details)
                VALUES ('worker', 'w1', 'TEST', 'INFO', '{}'::jsonb)
                RETURNING audit_event_id
                """
            )
            audit_id = int(cur.fetchone()["audit_event_id"])
        conn.commit()
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("UPDATE audit_events SET event_type = 'X' WHERE audit_event_id = %s", (audit_id,))
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute("DELETE FROM audit_events WHERE audit_event_id = %s", (audit_id,))

        # device_types: inmutable
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("UPDATE device_types SET description = 'x' WHERE device_type_id = 'generic-env'")
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute("DELETE FROM device_types WHERE device_type_id = 'generic-env'")

        # raw_messages: DELETE falla
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute("DELETE FROM raw_messages WHERE raw_message_id = %s", (raw_id,))

        # raw_messages: fijar observation_id una vez de NULL a valor
        raw2 = _insert_raw_message(conn, sample_sequence=2, classification="NEW")
        conn.commit()
        obs2 = _insert_observation(conn, raw_message_id=raw2, sample_sequence=2)
        conn.commit()
        assert obs2 > 0

        # segundo UPDATE de observation_id falla
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute(
                "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s",
                (obs_id, raw2),
            )

        # cambiar cualquier otra columna de raw_messages falla
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("UPDATE raw_messages SET topic = 'otro' WHERE raw_message_id = %s", (raw_id,))


def test_vista_missing_sequences(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url)

    with _connect(db_url) as conn:
        _seed_catalog(conn)
        # secuencias 0,1,4,2 (insertadas en ese orden) -> falta 3
        for seq in [0, 1, 4, 2]:
            _create_accepted_observation(conn, boot_counter=7, sample_sequence=seq)

        rows = _fetch_all(
            conn,
            """
            SELECT first_missing, last_missing, missing_count
            FROM missing_sequences
            WHERE node_id = 'node-001' AND boot_counter = 7
            ORDER BY first_missing
            """,
        )
        assert len(rows) == 1
        assert rows[0]["first_missing"] == 3
        assert rows[0]["last_missing"] == 3
        assert rows[0]["missing_count"] == 1

        # primera observación de arranque en seq=5 -> fila 0..4
        _create_accepted_observation(conn, boot_counter=9, sample_sequence=5)
        rows2 = _fetch_all(
            conn,
            """
            SELECT first_missing, last_missing, missing_count
            FROM missing_sequences
            WHERE node_id = 'node-001' AND boot_counter = 9
            ORDER BY first_missing
            """,
        )
        assert len(rows2) == 1
        assert rows2[0]["first_missing"] == 0
        assert rows2[0]["last_missing"] == 4
        assert rows2[0]["missing_count"] == 5


def test_roles_y_permisos(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url)

    with _connect(db_url) as conn:
        _seed_catalog(conn)
        raw_id, obs_id = _create_accepted_observation(conn, sample_sequence=10)

        # SET ROLE iot_worker
        with conn.transaction():
            conn.execute("SET ROLE iot_worker")
            # INSERT en raw_messages funciona
            conn.execute(
                """
                INSERT INTO raw_messages (
                    server_received_at, receiver_id, broker_id, topic,
                    mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                    validation_status, rejection_code, classification,
                    node_id, boot_counter, sample_sequence
                ) VALUES (
                    clock_timestamp(), 'w', 'b', 't', 1, false, false, %s, %s, 2,
                    'ACCEPTED', NULL, 'NEW', 'node-001', 0, 99
                )
                """,
                (b"{}", hashlib.sha256(b"{}").digest()),
            )
            conn.execute("RESET ROLE")

        # DELETE en raw_messages falla por permiso
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SET ROLE iot_worker")
            conn.execute("DELETE FROM raw_messages WHERE raw_message_id = %s", (raw_id,))

        # DELETE en observations falla por permiso
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SET ROLE iot_worker")
            conn.execute("DELETE FROM observations WHERE observation_id = %s", (obs_id,))

        # DELETE en node_state falla por permiso (insertamos uno primero como admin)
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO node_state (node_id, last_seen_at, last_boot_counter, last_sample_sequence, last_observation_id)
                VALUES ('node-001', clock_timestamp(), 0, 10, %s)
                ON CONFLICT (node_id) DO UPDATE SET last_observation_id = EXCLUDED.last_observation_id
                """,
                (obs_id,),
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SET ROLE iot_worker")
            conn.execute("DELETE FROM node_state WHERE node_id = 'node-001'")

        # UPDATE de raw_messages.payload falla por permiso
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SET ROLE iot_worker")
            conn.execute(
                "UPDATE raw_messages SET payload = %s WHERE raw_message_id = %s",
                (b"{ }", raw_id),
            )

        # UPDATE raw_messages SET observation_id está permitido por permisos.
        # Creamos un raw sin observation_id y una observación canónica; el trigger permite fijarlo una vez.
        # UPDATE raw_messages SET observation_id está permitido por permisos.
        # Creamos un raw sin observation_id y una observación canónica; iot_worker
        # debe poder fijar observation_id (una vez) por privilegio de columna.
        raw3 = _insert_raw_message(conn, sample_sequence=51, classification="NEW")
        conn.commit()
        obs_sha = hashlib.sha256(b"node-001:0:51:{}").digest()
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO observations (
                        node_id, boot_counter, sample_sequence, first_raw_message_id,
                        device_type_id, device_type_version, schema_version, delivery_type,
                        time_source, time_quality, device_utc_raw, device_utc,
                        server_received_at, observation_sha256, data
                    ) VALUES (
                        'node-001', 0, 51, %s, 'generic-env', 1, '1', 'LIVE',
                        'NTP', 'SYNCED', '2026-12-02T18:00:00Z', '2026-12-02T18:00:00Z'::timestamptz,
                        clock_timestamp(), %s, '{}'::jsonb
                    ) RETURNING observation_id
                    """,
                    (raw3, obs_sha),
                )
                obs3 = int(cur.fetchone()["observation_id"])
        # raw3.observation_id es NULL; como iot_worker, fijarlo debe pasar por permisos.
        with conn.transaction():
            conn.execute("SET ROLE iot_worker")
            conn.execute(
                "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s",
                (obs3, raw3),
            )
            conn.execute("RESET ROLE")
        row = _fetch_one(
            conn, "SELECT observation_id FROM raw_messages WHERE raw_message_id = %s", raw3
        )
        assert row is not None and int(row["observation_id"]) == obs3


def test_rechazado_invalid_utf8_bytes(temp_db: tuple[str, str, str]) -> None:
    _, db_url, _ = temp_db
    run_upgrade(db_url)

    payload = b"\xff\xfe"
    with _connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO raw_messages (
                    server_received_at, receiver_id, broker_id, topic,
                    mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                    validation_status, rejection_code, rejection_detail,
                    node_id, boot_counter, sample_sequence, classification
                ) VALUES (
                    clock_timestamp(), 'worker-test-1', 'mosquitto-test', 'iot/v1/t/n/telemetry',
                    1, false, false, %s, %s, %s,
                    'REJECTED', 'INVALID_UTF8', '{"reason":"bad utf8"}'::jsonb,
                    NULL, NULL, NULL, NULL
                ) RETURNING raw_message_id
                """,
                (payload, hashlib.sha256(payload).digest(), len(payload)),
            )
            raw_id = int(cur.fetchone()["raw_message_id"])
        conn.commit()

        row = _fetch_one(
            conn,
            "SELECT payload, payload_size, payload_sha256 FROM raw_messages WHERE raw_message_id = %s",
            raw_id,
        )
        assert row is not None
        got_payload = bytes(row["payload"])
        assert got_payload == payload
        assert int(row["payload_size"]) == len(payload)
        got_sha = bytes(row["payload_sha256"])
        assert got_sha == hashlib.sha256(payload).digest()
        assert len(got_sha) == 32

        # CHECK rechaza un sha de 31 bytes
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute(
                """
                    INSERT INTO raw_messages (
                        server_received_at, receiver_id, broker_id, topic,
                        mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
                        validation_status, rejection_code, classification
                    ) VALUES (
                        clock_timestamp(), 'w', 'b', 't', 1, false, false, %s, %s, %s,
                        'REJECTED', 'INVALID_UTF8', NULL
                    )
                    """,
                (payload, b"\x00" * 31, len(payload)),
            )
