"""Auditoría de cambios administrativos en ``audit_events`` (ADR-004 §2, solo inserción).

Cada cambio de catálogo escribe su evento en la MISMA transacción que el cambio:
si el cambio no se confirma, el evento tampoco, y viceversa.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

Severity = Literal["INFO", "WARNING", "CRITICAL"]
ActorType = Literal["user", "system"]


async def record_event(
    db: AsyncSession,
    *,
    event_type: str,
    actor_type: ActorType = "user",
    actor_id: str,
    severity: Severity = "INFO",
    tenant_id: str | None = None,
    node_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> int:
    result = await db.execute(
        text(
            """
            INSERT INTO audit_events
                (actor_type, actor_id, event_type, severity, tenant_id, node_id, details)
            VALUES (:actor_type, :actor_id, :event_type, :severity, :tenant_id, :node_id,
                    CAST(:details AS jsonb))
            RETURNING audit_event_id
            """
        ),
        {
            "actor_type": actor_type,
            "actor_id": actor_id,
            "event_type": event_type,
            "severity": severity,
            "tenant_id": tenant_id,
            "node_id": node_id,
            "details": json.dumps(details or {}, ensure_ascii=False, default=str, sort_keys=True),
        },
    )
    return int(result.scalar_one())


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Campos que cambian, con su valor anterior y nuevo."""
    return {
        key: {"before": before.get(key), "after": after.get(key)}
        for key in sorted(set(before) | set(after))
        if before.get(key) != after.get(key)
    }
