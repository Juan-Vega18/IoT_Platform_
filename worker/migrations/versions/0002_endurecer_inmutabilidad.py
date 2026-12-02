"""Endurecimiento de la inmutabilidad del esquema de PostgreSQL (ADR-006)."""

from __future__ import annotations

from alembic import op

revision = "0002_endurecer_inmutabilidad"
down_revision = "0001_esquema_inicial"
branch_labels = None
depends_on = None

_IMMUTABLE_TABLES = ("raw_messages", "observations", "audit_events", "device_types")
_TABLES = (
    "tenants",
    "users",
    "tenant_members",
    "nodes",
    "node_state",
    "alembic_version",
    *_IMMUTABLE_TABLES,
)
_INSERT_TIMESTAMPS = (
    ("raw_messages", "persisted_at"),
    ("observations", "persisted_at"),
    ("audit_events", "occurred_at"),
)
_TIMESTAMP_COLUMNS = ("persisted_at", "occurred_at")
_EXISTING_FUNCTIONS = ("forbid_mutation", "raw_messages_guard")
_NEW_FUNCTIONS = tuple(f"set_{column}" for column in _TIMESTAMP_COLUMNS)


def _set_owners(owner: str, functions: tuple[str, ...]) -> None:
    # PostgreSQL cambia también el dueño de las secuencias de identidad ligadas a cada tabla.
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} OWNER TO {owner}")
    op.execute(f"ALTER VIEW missing_sequences OWNER TO {owner}")
    for function in functions:
        op.execute(f"ALTER FUNCTION {function}() OWNER TO {owner}")


def upgrade() -> None:
    # Alembic debe ejecutarse como iot_migrator o con un login miembro de ese rol.
    # Para transferir objetos existentes, el login debe poder actuar como su dueño
    # e iot_migrator debe tener CREATE en el esquema. Un superusuario puede hacer el traspaso.
    for table in _IMMUTABLE_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_forbid_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
        )

    for column in _TIMESTAMP_COLUMNS:
        op.execute(
            f"""
            CREATE FUNCTION set_{column}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                NEW.{column} := pg_catalog.clock_timestamp();
                RETURN NEW;
            END $$
            """
        )

    for table, column in _INSERT_TIMESTAMPS:
        op.execute(
            f"CREATE TRIGGER {table}_set_{column} BEFORE INSERT ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION set_{column}()"
        )

    _set_owners("iot_migrator", _EXISTING_FUNCTIONS + _NEW_FUNCTIONS)


def downgrade() -> None:
    for table, column in _INSERT_TIMESTAMPS:
        op.execute(f"DROP TRIGGER {table}_set_{column} ON {table}")
    for function in _NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}()")
    for table in _IMMUTABLE_TABLES:
        op.execute(f"DROP TRIGGER {table}_forbid_truncate ON {table}")

    _set_owners("CURRENT_USER", _EXISTING_FUNCTIONS)
