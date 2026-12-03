"""Gráficas y tableros guardados por usuario y tenant.

Son **configuración de la interfaz**, no evidencia: guardan qué se grafica (nodos,
campos, eje, rango, agregación, umbrales), nunca valores medidos. Por eso pueden
editarse; aun así:

- ``chart_id``/``dashboard_id``, ``tenant_id``, ``created_by`` y ``created_at`` son
  inmutables (una gráfica no cambia de tenant ni de autor).
- No se borran filas: se archivan (``archived_at``) y el archivo es definitivo.
- ``revision`` crece en cada cambio (control de concurrencia optimista en la API).
- Cada cambio deja un evento en ``audit_events`` (lo escribe la API en la misma
  transacción).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "api_0002_graficas_tableros"
down_revision: str | Sequence[str] | None = "api_0001_auth_catalogo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("saved_charts", "dashboards")
_FUNCTIONS = ("guard_saved_views",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE saved_charts (
            chart_id      UUID PRIMARY KEY,
            tenant_id     TEXT   NOT NULL REFERENCES tenants,
            created_by    BIGINT NOT NULL REFERENCES users,
            name          TEXT   NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
            description   TEXT   CHECK (description IS NULL OR char_length(description) <= 2000),
            visibility    TEXT   NOT NULL DEFAULT 'private'
                                 CHECK (visibility IN ('private', 'tenant')),
            spec_version  INTEGER NOT NULL CHECK (spec_version >= 1),
            spec          JSONB  NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
            revision      INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            updated_by    BIGINT NOT NULL REFERENCES users,
            archived_at   TIMESTAMPTZ,
            archived_by   BIGINT REFERENCES users,
            CHECK ((archived_at IS NULL) = (archived_by IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX saved_charts_tenant_idx ON saved_charts (tenant_id, updated_at DESC) "
        "WHERE archived_at IS NULL"
    )
    op.execute(
        """
        CREATE TABLE dashboards (
            dashboard_id  UUID PRIMARY KEY,
            tenant_id     TEXT   NOT NULL REFERENCES tenants,
            created_by    BIGINT NOT NULL REFERENCES users,
            name          TEXT   NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
            description   TEXT   CHECK (description IS NULL OR char_length(description) <= 2000),
            visibility    TEXT   NOT NULL DEFAULT 'private'
                                 CHECK (visibility IN ('private', 'tenant')),
            -- [{"chart_id": "<uuid>", "width": "full"|"half"}], en orden de lectura
            layout        JSONB  NOT NULL CHECK (jsonb_typeof(layout) = 'array'),
            revision      INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            updated_by    BIGINT NOT NULL REFERENCES users,
            archived_at   TIMESTAMPTZ,
            archived_by   BIGINT REFERENCES users,
            CHECK ((archived_at IS NULL) = (archived_by IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX dashboards_tenant_idx ON dashboards (tenant_id, updated_at DESC) "
        "WHERE archived_at IS NULL"
    )

    # Una sola función para las dos tablas: la clave primaria es la primera columna.
    op.execute(
        """
        CREATE FUNCTION guard_saved_views() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            o jsonb := to_jsonb(OLD);
            n jsonb := to_jsonb(NEW);
            pk text := CASE TG_TABLE_NAME WHEN 'saved_charts' THEN 'chart_id'
                                          ELSE 'dashboard_id' END;
        BEGIN
            IF n->pk IS DISTINCT FROM o->pk
               OR n->'tenant_id' IS DISTINCT FROM o->'tenant_id'
               OR n->'created_by' IS DISTINCT FROM o->'created_by'
               OR n->'created_at' IS DISTINCT FROM o->'created_at' THEN
                RAISE EXCEPTION '%: id, tenant_id, created_by y created_at son inmutables',
                    TG_TABLE_NAME;
            END IF;
            IF OLD.archived_at IS NOT NULL THEN
                RAISE EXCEPTION '%: un elemento archivado no se modifica', TG_TABLE_NAME;
            END IF;
            IF NEW.revision <> OLD.revision + 1 THEN
                RAISE EXCEPTION '%: revision debe crecer de uno en uno', TG_TABLE_NAME;
            END IF;
            NEW.updated_at := pg_catalog.clock_timestamp();
            IF NEW.archived_at IS NOT NULL THEN
                NEW.archived_at := NEW.updated_at;
            END IF;
            RETURN NEW;
        END $$
        """
    )
    for table in _TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION guard_saved_views()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_forbid_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_delete()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_forbid_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_delete()"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE {table} TO iot_api")
        op.execute(f"ALTER TABLE {table} OWNER TO iot_migrator")
    for function in _FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function}() OWNER TO iot_migrator")


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
    for function in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
