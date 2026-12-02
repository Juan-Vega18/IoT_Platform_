"""Índices para la API de consultas de lectura (backend/app/queries).

Revision ID: 0003_indices_consultas
Revises: 0002_endurecer_inmutabilidad

Solo añade índices: no cambia tablas, restricciones, triggers ni permisos, y no
toca datos (la evidencia sigue siendo inmutable). Se crean con
``CREATE INDEX CONCURRENTLY`` fuera de la transacción de la migración, así que
no toman ``ACCESS EXCLUSIVE`` y pueden aplicarse con el worker en marcha (a
diferencia de 0002, ver ADR-006 "Ventana sin ingesta").

Cada índice responde a una consulta concreta de la API (medido con el banco de
``backend/tests/queries/bench``):

- ``observations_node_received_id_idx`` / ``observations_node_device_id_idx``:
  paginación por cursor ``(tiempo, observation_id)`` con orden total; los índices
  de ADR-004 solo tenían ``(node_id, tiempo)`` y obligaban a reordenar empates.
- ``raw_messages_observation_idx``: recepciones de una identidad (duplicados y
  conflictos enlazados) y la FK ``raw_messages.observation_id``, que no tenía índice.
- ``raw_messages_node_boot_class_idx``: recuento por arranque y clasificación del
  informe de integridad, solo índice.
- ``raw_messages_node_rejected_idx``: rechazos por nodo y código.
- ``raw_messages_node_class_received_idx``: listado de recepciones de un nodo
  filtrado por clasificación (DUPLICATED, IDENTITY_CONFLICT...) sin recorrer las NEW.
  El predicado es una lista ``IN`` y no ``IS DISTINCT FROM 'NEW'``: con esta forma el
  planificador sí demuestra que ``classification = 'X'`` cumple el predicado parcial.
- ``audit_events_node_type_idx``: eventos de integridad por nodo y tipo.
- ``nodes_tenant_idx``: filtro por tenant.

Si una creación concurrente falla, PostgreSQL deja el índice ``INVALID``; el
``upgrade`` lo detecta y lo recrea.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_indices_consultas"
down_revision: str | Sequence[str] | None = "0002_endurecer_inmutabilidad"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES: tuple[tuple[str, str], ...] = (
    (
        "observations_node_received_id_idx",
        "observations (node_id, server_received_at, observation_id)",
    ),
    (
        "observations_node_device_id_idx",
        "observations (node_id, device_utc, observation_id) WHERE device_utc IS NOT NULL",
    ),
    (
        "raw_messages_observation_idx",
        "raw_messages (observation_id) WHERE observation_id IS NOT NULL",
    ),
    (
        "raw_messages_node_boot_class_idx",
        "raw_messages (node_id, boot_counter, classification) WHERE validation_status = 'ACCEPTED'",
    ),
    (
        "raw_messages_node_rejected_idx",
        "raw_messages (node_id, rejection_code) WHERE validation_status = 'REJECTED'",
    ),
    (
        "raw_messages_node_class_received_idx",
        "raw_messages (node_id, classification, server_received_at, raw_message_id) "
        "WHERE classification IN ('GAP', 'OUT_OF_ORDER', 'DUPLICATED', 'IDENTITY_CONFLICT')",
    ),
    (
        "audit_events_node_type_idx",
        "audit_events (node_id, event_type, occurred_at)",
    ),
    ("nodes_tenant_idx", "nodes (tenant_id)"),
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, definition in INDEXES:
            # Un intento previo interrumpido deja el índice INVALID: se elimina y se recrea.
            op.execute(
                f"""
                DO $$
                BEGIN
                    IF EXISTS (
                        SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                        WHERE c.relname = '{name}' AND NOT i.indisvalid
                    ) THEN
                        EXECUTE 'DROP INDEX {name}';
                    END IF;
                END $$
                """
            )
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {definition}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _ in reversed(INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
