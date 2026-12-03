"""Alta robusta de nodos: ficha versionada, fotos y nodos simulados.

No toca las tablas de evidencia ni el contrato (ADR-003/004). Añade:

- ``node_photos``: fotos del nodo instalado (JPEG, PNG o WebP, máx. 2 MiB), con su
  SHA-256. Solo inserción: una foto no se edita ni se borra; se sube otra.
- ``node_profiles``: ficha técnica del nodo (plataforma, microcontrolador, firmware,
  sensores, ubicación, conectividad, alimentación, muestreo y reloj esperados) como
  JSON **versionado**. Cada cambio es una versión nueva (``version = última + 1``) con
  su huella SHA-256 (JCS), autor, fecha y nota; nunca se reescribe una versión.
- ``simulated_nodes``: configuración deseada de los nodos simulados desde la interfaz
  y el estado que informa el servicio ``simulator/``. Un nodo simulado es un nodo
  normal del registro: sus mensajes pasan por el broker y el worker como los de un
  nodo físico; la ficha lo marca con ``hardware.platform = 'simulated'``.
- Rol ``iot_simulator``: lee la configuración y solo escribe las columnas ``reported_*``.

La identidad ``(node_id, boot_counter, sample_sequence)`` no cambia: estas tablas solo
cuelgan de ``nodes.node_id`` (inmutable, ``api_0001``).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "api_0003_alta_nodos"
down_revision: str | Sequence[str] | None = "api_0002_graficas_tableros"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("node_photos", "node_profiles", "simulated_nodes")
_FUNCTIONS = ("guard_node_profiles", "guard_simulated_nodes", "forbid_update")


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'iot_simulator') THEN
                CREATE ROLE iot_simulator NOLOGIN;
            END IF;
        END $$
        """
    )
    op.execute(
        "COMMENT ON ROLE iot_simulator IS "
        "'Servicio de nodos simulados: lee simulated_nodes y escribe solo reported_*'"
    )

    # ---------- Fotos ----------
    op.execute(
        """
        CREATE TABLE node_photos (
            photo_id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            node_id       TEXT   NOT NULL REFERENCES nodes,
            content_type  TEXT   NOT NULL
                          CHECK (content_type IN ('image/jpeg','image/png','image/webp')),
            content       BYTEA  NOT NULL
                          CHECK (octet_length(content) BETWEEN 1 AND 2097152),
            sha256        BYTEA  NOT NULL CHECK (octet_length(sha256) = 32),
            uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            uploaded_by   BIGINT NOT NULL REFERENCES users,
            UNIQUE (photo_id, node_id)
        )
        """
    )
    op.execute("CREATE INDEX node_photos_node_idx ON node_photos (node_id, photo_id DESC)")

    # ---------- Ficha versionada ----------
    op.execute(
        """
        CREATE TABLE node_profiles (
            node_id         TEXT    NOT NULL REFERENCES nodes,
            version         INTEGER NOT NULL CHECK (version >= 1),
            profile         JSONB   NOT NULL CHECK (jsonb_typeof(profile) = 'object'),
            profile_sha256  BYTEA   NOT NULL CHECK (octet_length(profile_sha256) = 32),
            photo_id        BIGINT,
            change_note     TEXT CHECK (char_length(change_note) <= 500),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            created_by      BIGINT NOT NULL REFERENCES users,
            PRIMARY KEY (node_id, version),
            -- La foto tiene que ser de ESTE nodo.
            FOREIGN KEY (photo_id, node_id) REFERENCES node_photos (photo_id, node_id)
        )
        """
    )
    op.execute(
        """
        CREATE FUNCTION forbid_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '%: solo inserción; un cambio es una fila nueva', TG_TABLE_NAME;
        END $$
        """
    )
    # Versiones consecutivas y nunca sobre un nodo dado de baja.
    op.execute(
        """
        CREATE FUNCTION guard_node_profiles() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            last_version INTEGER;
            node_status  TEXT;
        BEGIN
            SELECT status INTO node_status FROM public.nodes WHERE node_id = NEW.node_id;
            IF node_status = 'retired' THEN
                RAISE EXCEPTION 'node_profiles: un nodo dado de baja no cambia de ficha';
            END IF;
            SELECT max(version) INTO last_version
              FROM public.node_profiles WHERE node_id = NEW.node_id;
            IF NEW.version <> COALESCE(last_version, 0) + 1 THEN
                RAISE EXCEPTION 'node_profiles: la versión debe ser % y es %',
                    COALESCE(last_version, 0) + 1, NEW.version;
            END IF;
            NEW.created_at := pg_catalog.clock_timestamp();
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER node_profiles_guard BEFORE INSERT ON node_profiles "
        "FOR EACH ROW EXECUTE FUNCTION guard_node_profiles()"
    )

    # ---------- Nodos simulados ----------
    op.execute(
        """
        CREATE TABLE simulated_nodes (
            node_id                   TEXT PRIMARY KEY REFERENCES nodes,
            tenant_id                 TEXT NOT NULL REFERENCES tenants,
            config                    JSONB NOT NULL CHECK (jsonb_typeof(config) = 'object'),
            config_revision           INTEGER NOT NULL DEFAULT 1 CHECK (config_revision >= 1),
            desired_state             TEXT NOT NULL CHECK (desired_state IN ('running','stopped')),
            created_at                TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            created_by                BIGINT NOT NULL REFERENCES users,
            updated_at                TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            updated_by                BIGINT NOT NULL REFERENCES users,
            -- Lo informa el servicio simulator/ (rol iot_simulator).
            reported_state            TEXT CHECK (reported_state IN ('running','stopped','error')),
            reported_config_revision  INTEGER,
            reported_boot_counter     BIGINT,
            reported_sample_sequence  BIGINT,
            reported_published        BIGINT,
            reported_pending          INTEGER,
            reported_error            TEXT CHECK (char_length(reported_error) <= 1000),
            reported_at               TIMESTAMPTZ
        )
        """
    )
    op.execute("CREATE INDEX simulated_nodes_tenant_idx ON simulated_nodes (tenant_id, node_id)")
    op.execute(
        """
        CREATE FUNCTION guard_simulated_nodes() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (SELECT FROM public.nodes
                               WHERE node_id = NEW.node_id AND tenant_id = NEW.tenant_id) THEN
                    RAISE EXCEPTION 'simulated_nodes: el nodo no es de ese tenant';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.node_id IS DISTINCT FROM OLD.node_id
               OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at
               OR NEW.created_by IS DISTINCT FROM OLD.created_by THEN
                RAISE EXCEPTION
                  'simulated_nodes: node_id, tenant_id, created_at y created_by son inmutables';
            END IF;
            IF NEW.config IS DISTINCT FROM OLD.config
               AND NEW.config_revision <> OLD.config_revision + 1 THEN
                RAISE EXCEPTION 'simulated_nodes: cada cambio de config sube config_revision en 1';
            END IF;
            IF NEW.config IS NOT DISTINCT FROM OLD.config
               AND NEW.config_revision <> OLD.config_revision THEN
                RAISE EXCEPTION 'simulated_nodes: config_revision solo cambia con la config';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER simulated_nodes_guard BEFORE INSERT OR UPDATE ON simulated_nodes "
        "FOR EACH ROW EXECUTE FUNCTION guard_simulated_nodes()"
    )

    # ---------- Solo inserción / sin borrados ----------
    for table in ("node_photos", "node_profiles"):
        op.execute(
            f"CREATE TRIGGER {table}_forbid_update BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_update()"
        )
    for table in _TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_forbid_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_delete()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_forbid_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_delete()"
        )

    # ---------- Permisos (ADR-004 §6) ----------
    op.execute("GRANT SELECT, INSERT ON TABLE node_photos, node_profiles TO iot_api")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (config, config_revision, desired_state, updated_at, "
        "updated_by) ON TABLE simulated_nodes TO iot_api"
    )
    op.execute("GRANT SELECT ON TABLE simulated_nodes TO iot_api")
    op.execute("GRANT USAGE, SELECT ON SEQUENCE node_photos_photo_id_seq TO iot_api")
    op.execute("GRANT USAGE ON SCHEMA public TO iot_simulator")
    op.execute("GRANT SELECT ON TABLE simulated_nodes, nodes TO iot_simulator")
    op.execute(
        "GRANT UPDATE (reported_state, reported_config_revision, reported_boot_counter, "
        "reported_sample_sequence, reported_published, reported_pending, reported_error, "
        "reported_at) ON TABLE simulated_nodes TO iot_simulator"
    )

    # ---------- Dueño iot_migrator (ADR-006 §2) ----------
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} OWNER TO iot_migrator")
    for function in _FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function}() OWNER TO iot_migrator")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    for function in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
