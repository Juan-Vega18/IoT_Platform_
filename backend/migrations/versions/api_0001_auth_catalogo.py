"""Autenticación, credenciales MQTT por nodo y guardas del catálogo (fase 4).

Se apoya en el esquema que crean las migraciones del worker (ADR-004 ``0001`` y
ADR-006 ``0002``) y NO modifica sus tablas de evidencia. Añade:

- ``platform_admins``: usuarios con permisos globales (tipos de dispositivo, tenants).
- ``auth_refresh_tokens``: refresh tokens opacos (solo su SHA-256), con rotación y
  detección de reutilización por familia.
- ``node_mqtt_credentials``: credenciales MQTT por nodo (hash argon2id, nunca la
  contraseña), con historial; una sola activa por nodo.
- Guardas en ``tenants``, ``users``, ``nodes`` y ``tenant_members``: la identidad no
  se edita ni se borra (``node_id`` nunca se reutiliza; baja = ``retired``, sin vuelta).
- Permisos para ``iot_api`` (ADR-004 §6) y dueño ``iot_migrator`` (ADR-006).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "api_0001_auth_catalogo"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TABLES = ("platform_admins", "auth_refresh_tokens", "node_mqtt_credentials")
_NEW_FUNCTIONS = (
    "guard_tenants",
    "guard_users",
    "guard_nodes",
    "guard_node_mqtt_credentials",
    "forbid_delete",
)


def upgrade() -> None:
    # La API va después del esquema del worker; si no está, se para aquí.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.nodes') IS NULL
               OR to_regclass('public.audit_events') IS NULL
               OR to_regprocedure('public.set_occurred_at()') IS NULL THEN
                RAISE EXCEPTION
                  'Faltan las migraciones del worker (0001 y 0002). Aplica worker/alembic.ini primero.';
            END IF;
        END $$
        """
    )

    # ---------- Administradores de plataforma ----------
    op.execute(
        """
        CREATE TABLE platform_admins (
            user_id     BIGINT PRIMARY KEY REFERENCES users,
            granted_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            granted_by  BIGINT REFERENCES users      -- NULL = arranque por CLI
        )
        """
    )

    # ---------- Refresh tokens (opacos; solo se guarda su SHA-256) ----------
    op.execute(
        """
        CREATE TABLE auth_refresh_tokens (
            token_id       UUID PRIMARY KEY,
            family_id      UUID   NOT NULL,
            user_id        BIGINT NOT NULL REFERENCES users,
            token_sha256   BYTEA  NOT NULL UNIQUE CHECK (octet_length(token_sha256) = 32),
            issued_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            expires_at     TIMESTAMPTZ NOT NULL,
            used_at        TIMESTAMPTZ,
            replaced_by    UUID REFERENCES auth_refresh_tokens,
            revoked_at     TIMESTAMPTZ,
            revoke_reason  TEXT CHECK (revoke_reason IN
                             ('LOGOUT','REUSE_DETECTED','PASSWORD_CHANGED',
                              'USER_DEACTIVATED','ADMIN')),
            client_ip      INET,
            user_agent     TEXT,
            CHECK (expires_at > issued_at),
            CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX auth_refresh_tokens_family_idx ON auth_refresh_tokens (family_id)")
    op.execute(
        "CREATE INDEX auth_refresh_tokens_user_active_idx ON auth_refresh_tokens (user_id) "
        "WHERE revoked_at IS NULL"
    )

    # ---------- Credenciales MQTT por nodo ----------
    op.execute(
        """
        CREATE TABLE node_mqtt_credentials (
            credential_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            node_id          TEXT   NOT NULL REFERENCES nodes,
            mqtt_username    TEXT   NOT NULL,
            mqtt_client_id   TEXT   NOT NULL,
            password_hash    TEXT   NOT NULL,        -- argon2id; nunca la contraseña
            publish_topics   TEXT[] NOT NULL,
            subscribe_topics TEXT[] NOT NULL,
            issued_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            issued_by        BIGINT NOT NULL REFERENCES users,
            revoked_at       TIMESTAMPTZ,
            revoked_by       BIGINT REFERENCES users,
            revoke_reason    TEXT CHECK (revoke_reason IN ('ROTATED','REVOKED','NODE_RETIRED')),
            CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
            CHECK (mqtt_client_id = node_id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX node_mqtt_credentials_one_active ON node_mqtt_credentials (node_id) "
        "WHERE revoked_at IS NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX node_mqtt_credentials_username_active "
        "ON node_mqtt_credentials (mqtt_username) WHERE revoked_at IS NULL"
    )

    # ---------- Guardas ----------
    op.execute(
        """
        CREATE FUNCTION forbid_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '%: no se borran filas (baja lógica y auditoría)', TG_TABLE_NAME;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_tenants() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'tenants: tenant_id y created_at son inmutables';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_users() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.user_id IS DISTINCT FROM OLD.user_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'users: user_id y created_at son inmutables';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    # node_id es parte de la identidad (node_id, boot_counter, sample_sequence):
    # no cambia nunca, no se reasigna a otro tenant, no cambia de tipo de dispositivo
    # (otro instrumento = otro node_id) y la baja es definitiva.
    op.execute(
        """
        CREATE FUNCTION guard_nodes() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.node_id IS DISTINCT FROM OLD.node_id
               OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.device_type_id IS DISTINCT FROM OLD.device_type_id
               OR NEW.initial_boot_counter IS DISTINCT FROM OLD.initial_boot_counter
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION
                  'nodes: node_id, tenant_id, device_type_id, initial_boot_counter y created_at son inmutables';
            END IF;
            IF OLD.status = 'retired' THEN
                RAISE EXCEPTION 'nodes: un nodo dado de baja no se modifica ni se reactiva';
            END IF;
            IF NEW.status = 'retired' THEN
                NEW.retired_at := pg_catalog.clock_timestamp();
            ELSIF NEW.retired_at IS NOT NULL THEN
                RAISE EXCEPTION 'nodes: retired_at solo se fija al dar de baja';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_node_mqtt_credentials() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.revoked_at IS NOT NULL THEN
                RAISE EXCEPTION 'node_mqtt_credentials: una credencial revocada no cambia';
            END IF;
            IF (to_jsonb(NEW) - 'revoked_at' - 'revoked_by' - 'revoke_reason')
               IS DISTINCT FROM (to_jsonb(OLD) - 'revoked_at' - 'revoked_by' - 'revoke_reason') THEN
                RAISE EXCEPTION 'node_mqtt_credentials: solo se puede revocar';
            END IF;
            NEW.revoked_at := pg_catalog.clock_timestamp();
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER tenants_guard BEFORE UPDATE ON tenants "
        "FOR EACH ROW EXECUTE FUNCTION guard_tenants()"
    )
    op.execute(
        "CREATE TRIGGER users_guard BEFORE UPDATE ON users "
        "FOR EACH ROW EXECUTE FUNCTION guard_users()"
    )
    op.execute(
        "CREATE TRIGGER nodes_guard BEFORE UPDATE ON nodes "
        "FOR EACH ROW EXECUTE FUNCTION guard_nodes()"
    )
    op.execute(
        "CREATE TRIGGER node_mqtt_credentials_guard BEFORE UPDATE ON node_mqtt_credentials "
        "FOR EACH ROW EXECUTE FUNCTION guard_node_mqtt_credentials()"
    )
    for table in ("tenants", "users", "nodes", "node_mqtt_credentials"):
        op.execute(
            f"CREATE TRIGGER {table}_forbid_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_delete()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_forbid_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_delete()"
        )

    # ---------- Permisos (ADR-004 §6) ----------
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON TABLE auth_refresh_tokens, node_mqtt_credentials "
        "TO iot_api"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON TABLE platform_admins TO iot_api")
    # Quitar a alguien de un tenant es una baja de pertenencia, no de identidad.
    op.execute("GRANT DELETE ON TABLE tenant_members TO iot_api")
    op.execute(
        "GRANT USAGE, SELECT ON SEQUENCE node_mqtt_credentials_credential_id_seq TO iot_api"
    )
    # El worker podrá validar credenciales en el futuro sin ver nada más de auth.
    op.execute("GRANT SELECT ON TABLE node_mqtt_credentials TO iot_worker")

    # ---------- Dueño iot_migrator (ADR-006 §2) ----------
    for table in (*_NEW_TABLES, "alembic_version_api"):
        op.execute(f"ALTER TABLE {table} OWNER TO iot_migrator")
    for function in _NEW_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function}() OWNER TO iot_migrator")


def downgrade() -> None:
    for table in ("tenants", "users", "nodes", "node_mqtt_credentials"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_forbid_delete ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_forbid_truncate ON {table}")
    op.execute("DROP TRIGGER IF EXISTS tenants_guard ON tenants")
    op.execute("DROP TRIGGER IF EXISTS users_guard ON users")
    op.execute("DROP TRIGGER IF EXISTS nodes_guard ON nodes")
    op.execute("REVOKE DELETE ON TABLE tenant_members FROM iot_api")
    op.execute("DROP TABLE node_mqtt_credentials")
    op.execute("DROP TABLE auth_refresh_tokens")
    op.execute("DROP TABLE platform_admins")
    for function in _NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
    op.execute("ALTER TABLE alembic_version_api OWNER TO CURRENT_USER")
