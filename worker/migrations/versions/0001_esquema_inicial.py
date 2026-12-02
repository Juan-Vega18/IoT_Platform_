"""Esquema inicial de PostgreSQL (ADR-004).

Revision ID: 0001_esquema_inicial
Revises:
Create Date: 2026-12-02 00:00:00+00:00
"""

# ruff: noqa: E501

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# Identificadores de revisión de Alembic.
revision: str = "0001_esquema_inicial"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ========== Catálogo ==========
    op.execute(
        """
        CREATE TABLE tenants (
            tenant_id     TEXT PRIMARY KEY CHECK (tenant_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
            name          TEXT NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE users (
            user_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            email         TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,              -- argon2id; nunca la contraseña
            is_active     BOOLEAN NOT NULL DEFAULT true,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE tenant_members (
            tenant_id     TEXT   NOT NULL REFERENCES tenants,
            user_id       BIGINT NOT NULL REFERENCES users,
            role          TEXT   NOT NULL CHECK (role IN ('owner','operator','viewer')),
            PRIMARY KEY (tenant_id, user_id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE device_types (
            device_type_id TEXT    NOT NULL CHECK (device_type_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
            version        INTEGER NOT NULL CHECK (version >= 1),
            data_schema    JSONB   NOT NULL,          -- JSON Schema de 'data' (ADR-003 §7)
            schema_sha256  BYTEA   NOT NULL CHECK (octet_length(schema_sha256) = 32),
            description    TEXT,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (device_type_id, version)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE nodes (
            node_id             TEXT PRIMARY KEY CHECK (node_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
            tenant_id           TEXT    NOT NULL REFERENCES tenants,
            device_type_id      TEXT    NOT NULL,
            device_type_version INTEGER NOT NULL,
            alias               TEXT,
            initial_boot_counter BIGINT NOT NULL DEFAULT 0,  -- ADR-003 §5.4
            status              TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
            created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            retired_at          TIMESTAMPTZ,
            FOREIGN KEY (device_type_id, device_type_version) REFERENCES device_types
        )
        """
    )
    # node_id nunca se borra ni se reutiliza: baja = status 'retired'.

    # ========== Recepción cruda: cada mensaje que entrega el broker ==========
    op.execute(
        """
        CREATE TABLE raw_messages (
            raw_message_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            server_received_at TIMESTAMPTZ NOT NULL,          -- capturado en el callback MQTT
            persisted_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            receiver_id        TEXT NOT NULL,                 -- client ID de la réplica del worker
            broker_id          TEXT NOT NULL,                 -- p. ej. 'hivemq-cloud', 'mosquitto-prod'
            topic              TEXT NOT NULL,
            mqtt_qos           SMALLINT NOT NULL CHECK (mqtt_qos IN (0,1,2)),
            mqtt_retain        BOOLEAN  NOT NULL,
            mqtt_dup           BOOLEAN  NOT NULL,
            payload            BYTEA    NOT NULL,             -- bytes exactos recibidos
            payload_sha256     BYTEA    NOT NULL CHECK (octet_length(payload_sha256) = 32),
            payload_size       INTEGER  NOT NULL CHECK (payload_size = octet_length(payload)),
            validation_status  TEXT NOT NULL CHECK (validation_status IN ('ACCEPTED','REJECTED')),
            rejection_code     TEXT,
            rejection_detail   JSONB,
            -- identidad extraída si se pudo leer (también en rechazados, para auditoría)
            node_id            TEXT,
            boot_counter       BIGINT,
            sample_sequence    BIGINT,
            classification     TEXT CHECK (classification IN
                                 ('NEW','GAP','OUT_OF_ORDER','DUPLICATED','IDENTITY_CONFLICT')),
            observation_id     BIGINT,                        -- FK abajo
            CHECK ((validation_status = 'REJECTED') = (rejection_code IS NOT NULL)),
            CHECK ((validation_status = 'ACCEPTED') = (classification IS NOT NULL))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX raw_messages_node_received_idx ON raw_messages (node_id, server_received_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX raw_messages_rejected_idx ON raw_messages (rejection_code, server_received_at DESC)
            WHERE validation_status = 'REJECTED'
        """
    )
    op.execute(
        """
        CREATE INDEX raw_messages_sha_idx ON raw_messages (payload_sha256)
        """
    )

    # ========== Observaciones canónicas: una fila por identidad ==========
    op.execute(
        """
        CREATE TABLE observations (
            observation_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            node_id              TEXT   NOT NULL REFERENCES nodes,
            boot_counter         BIGINT NOT NULL CHECK (boot_counter BETWEEN 0 AND 9007199254740991),
            sample_sequence      BIGINT NOT NULL CHECK (sample_sequence BETWEEN 0 AND 9007199254740991),
            first_raw_message_id BIGINT NOT NULL UNIQUE REFERENCES raw_messages,
            device_type_id       TEXT    NOT NULL,
            device_type_version  INTEGER NOT NULL,
            schema_version       TEXT    NOT NULL,
            delivery_type        TEXT    NOT NULL CHECK (delivery_type IN ('LIVE','BACKLOG')),
            time_source          TEXT    NOT NULL CHECK (time_source IN ('NTP','GPS','RTC','ESTIMATED','NONE')),
            time_quality         TEXT    NOT NULL CHECK (time_quality IN ('SYNCED','UNSYNCED','NO_DEVICE_TIME')),
            device_utc_raw       TEXT,                        -- texto tal como vino
            device_utc           TIMESTAMPTZ,                 -- parseado, NULL si NO_DEVICE_TIME
            device_uptime_ms     BIGINT,
            time_uncertainty_ms  DOUBLE PRECISION,
            server_received_at   TIMESTAMPTZ NOT NULL,        -- de la primera recepción
            persisted_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            observation_sha256   BYTEA NOT NULL CHECK (octet_length(observation_sha256) = 32),
            data                 JSONB NOT NULL,              -- copia de consulta; la verdad es raw_messages.payload
            UNIQUE (node_id, boot_counter, sample_sequence),
            FOREIGN KEY (device_type_id, device_type_version) REFERENCES device_types,
            CHECK ((time_quality = 'NO_DEVICE_TIME') = (device_utc IS NULL))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX observations_node_device_time_idx ON observations (node_id, device_utc DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX observations_node_received_idx    ON observations (node_id, server_received_at DESC)
        """
    )

    op.execute(
        """
        ALTER TABLE raw_messages ADD CONSTRAINT raw_messages_observation_fk
            FOREIGN KEY (observation_id) REFERENCES observations
        """
    )

    # ========== Proyección de estado (derivable; se puede reconstruir) ==========
    op.execute(
        """
        CREATE TABLE node_state (
            node_id              TEXT PRIMARY KEY REFERENCES nodes,
            last_seen_at         TIMESTAMPTZ NOT NULL,
            last_boot_counter    BIGINT NOT NULL,
            last_sample_sequence BIGINT NOT NULL,
            last_observation_id  BIGINT NOT NULL REFERENCES observations
        )
        """
    )

    # ========== Auditoría (solo inserción) ==========
    op.execute(
        """
        CREATE TABLE audit_events (
            audit_event_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            occurred_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            actor_type      TEXT NOT NULL CHECK (actor_type IN ('worker','user','system','migration')),
            actor_id        TEXT NOT NULL,
            event_type      TEXT NOT NULL,
            severity        TEXT NOT NULL CHECK (severity IN ('INFO','WARNING','CRITICAL')),
            tenant_id       TEXT REFERENCES tenants,
            node_id         TEXT,
            raw_message_id  BIGINT REFERENCES raw_messages,
            observation_id  BIGINT REFERENCES observations,
            details         JSONB NOT NULL DEFAULT '{}'
        )
        """
    )
    op.execute(
        """
        CREATE INDEX audit_events_node_idx ON audit_events (node_id, occurred_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX audit_events_type_idx ON audit_events (event_type, occurred_at DESC)
        """
    )

    # ========== Inmutabilidad ==========
    op.execute(
        """
        CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% es solo de inserción (ADR-004)', TG_TABLE_NAME;
        END $$
        """
    )

    op.execute(
        """
        CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events
            FOR EACH ROW EXECUTE FUNCTION forbid_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER observations_immutable BEFORE UPDATE OR DELETE ON observations
            FOR EACH ROW EXECUTE FUNCTION forbid_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER device_types_immutable BEFORE UPDATE OR DELETE ON device_types
            FOR EACH ROW EXECUTE FUNCTION forbid_mutation()
        """
    )

    # raw_messages: los bytes y la recepción no cambian nunca; solo se permite
    # completar observation_id una vez (la fila cruda se inserta antes que la observación).
    op.execute(
        """
        CREATE FUNCTION raw_messages_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'raw_messages es solo de inserción (ADR-004)';
            END IF;
            IF OLD.observation_id IS NOT NULL
               OR (to_jsonb(NEW) - 'observation_id') IS DISTINCT FROM (to_jsonb(OLD) - 'observation_id') THEN
                RAISE EXCEPTION 'raw_messages: solo se puede fijar observation_id una vez (ADR-004)';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER raw_messages_immutable BEFORE UPDATE OR DELETE ON raw_messages
            FOR EACH ROW EXECUTE FUNCTION raw_messages_guard()
        """
    )

    # ========== Huecos actuales (derivados, nunca almacenados como verdad) ==========
    op.execute(
        """
        CREATE VIEW missing_sequences AS
        SELECT node_id, boot_counter,
               prev_seq + 1 AS first_missing,
               sample_sequence - 1 AS last_missing,
               sample_sequence - prev_seq - 1 AS missing_count
        FROM (
            SELECT node_id, boot_counter, sample_sequence,
                   COALESCE(lag(sample_sequence) OVER w, -1) AS prev_seq
            FROM observations
            WINDOW w AS (PARTITION BY node_id, boot_counter ORDER BY sample_sequence)
        ) s
        WHERE sample_sequence - prev_seq > 1
        """
    )

    # ========== Roles de base de datos (ADR-004 §6) ==========
    # Roles globales al clúster, idempotentes. Sin contraseñas.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_migrator') THEN
                CREATE ROLE iot_migrator NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_worker') THEN
                CREATE ROLE iot_worker NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_api') THEN
                CREATE ROLE iot_api NOLOGIN;
            END IF;
        END
        $$;
        """
    )
    # iot_migrator: dueño de las tablas no hace falta; basta un comentario.
    op.execute("COMMENT ON ROLE iot_migrator IS 'Rol DDL para migraciones Alembic (ADR-004 §6)'")

    # Permisos iot_worker
    op.execute("GRANT USAGE ON SCHEMA public TO iot_worker")
    op.execute(
        "GRANT SELECT ON TABLE tenants, device_types, nodes, observations, node_state, raw_messages TO iot_worker"
    )
    op.execute(
        "GRANT INSERT ON TABLE raw_messages, observations, audit_events, node_state TO iot_worker"
    )
    op.execute("GRANT UPDATE ON TABLE node_state TO iot_worker")
    op.execute("GRANT UPDATE (observation_id) ON TABLE raw_messages TO iot_worker")
    op.execute(
        "GRANT USAGE, SELECT ON SEQUENCE raw_messages_raw_message_id_seq, observations_observation_id_seq, audit_events_audit_event_id_seq TO iot_worker"
    )

    # Permisos iot_api
    op.execute("GRANT USAGE ON SCHEMA public TO iot_api")
    op.execute(
        "GRANT SELECT ON TABLE tenants, users, tenant_members, device_types, nodes, raw_messages, observations, node_state, audit_events TO iot_api"
    )
    op.execute("GRANT SELECT ON TABLE missing_sequences TO iot_api")
    op.execute("GRANT INSERT, UPDATE ON TABLE tenants, users, tenant_members, nodes TO iot_api")
    op.execute("GRANT INSERT ON TABLE device_types, audit_events TO iot_api")
    op.execute(
        "GRANT USAGE, SELECT ON SEQUENCE users_user_id_seq, raw_messages_raw_message_id_seq, observations_observation_id_seq, audit_events_audit_event_id_seq TO iot_api"
    )


def downgrade() -> None:
    # Los roles son globales al clúster; solo se revocan permisos en esta BD.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_api') THEN
                EXECUTE format('REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM %I', 'iot_api');
                EXECUTE format('REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM %I', 'iot_api');
                EXECUTE format('REVOKE USAGE ON SCHEMA public FROM %I', 'iot_api');
            END IF;
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_worker') THEN
                EXECUTE format('REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM %I', 'iot_worker');
                EXECUTE format('REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM %I', 'iot_worker');
                EXECUTE format('REVOKE USAGE ON SCHEMA public FROM %I', 'iot_worker');
            END IF;
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_migrator') THEN
                EXECUTE format('REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM %I', 'iot_migrator');
                EXECUTE format('REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM %I', 'iot_migrator');
                EXECUTE format('REVOKE USAGE ON SCHEMA public FROM %I', 'iot_migrator');
            END IF;
        END
        $$;
        """
    )
    # Vista
    op.execute("DROP VIEW IF EXISTS missing_sequences")

    # Triggers
    op.execute("DROP TRIGGER IF EXISTS raw_messages_immutable ON raw_messages")
    op.execute("DROP TRIGGER IF EXISTS device_types_immutable ON device_types")
    op.execute("DROP TRIGGER IF EXISTS observations_immutable ON observations")
    op.execute("DROP TRIGGER IF EXISTS audit_events_immutable ON audit_events")

    # Funciones
    op.execute("DROP FUNCTION IF EXISTS raw_messages_guard()")
    op.execute("DROP FUNCTION IF EXISTS forbid_mutation()")

    # Tablas en orden inverso (respetando FK)
    op.execute("ALTER TABLE raw_messages DROP CONSTRAINT IF EXISTS raw_messages_observation_fk")
    op.execute("DROP TABLE IF EXISTS audit_events")
    op.execute("DROP TABLE IF EXISTS node_state")
    op.execute("DROP TABLE IF EXISTS observations")
    op.execute("DROP TABLE IF EXISTS raw_messages")
    op.execute("DROP TABLE IF EXISTS nodes")
    op.execute("DROP TABLE IF EXISTS device_types")
    op.execute("DROP TABLE IF EXISTS tenant_members")
    op.execute("DROP TABLE IF EXISTS users")
    op.execute("DROP TABLE IF EXISTS tenants")
