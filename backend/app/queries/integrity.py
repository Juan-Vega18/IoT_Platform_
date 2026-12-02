"""Informe de integridad por nodo y arranque (ADR-004 §3).

Todo se deriva de la evidencia guardada en una sola instantánea (transacción
``REPEATABLE READ, READ ONLY``):

- ``observations``: identidades distintas por arranque, primera y última secuencia.
- ``missing_sequences``: huecos **actuales** (lo que falta hoy).
- ``raw_messages``: cómo se clasificó cada recepción (duplicados, fuera de orden,
  conflictos, rechazos).
- ``audit_events``: huecos detectados en su momento, regresiones de arranque y
  caídas del receptor.
"""

# S608: el SQL se compone solo con fragmentos fijos de este paquete (columnas y
# condiciones elegidas de tablas cerradas); todo valor del usuario va como parámetro.
# ruff: noqa: S608

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import text

from .deps import Node, ReadDB
from .params import check_range, require_aware, utc_iso
from .schemas import BootIntegrity, Gap, IntegrityReport, IntegrityTotals, ReceiverOutage

router = APIRouter()

LIMITATIONS = [
    "Las pérdidas al final de un arranque (muestras posteriores a la última recibida) no "
    "son detectables hasta que el nodo informe dónde terminó (ADR-004 §3, punto ciego).",
    "missing_count cuenta desde sample_sequence 0 hasta la última secuencia recibida del "
    "arranque; un arranque que empieza con secuencia > 0 cuenta esas secuencias como faltantes.",
    "duplicates/out_of_order/conflicts cuentan recepciones (raw_messages), no observaciones.",
]


@router.get("/nodes/{node_id}/integrity", response_model=IntegrityReport)
async def get_integrity(
    node: Node,
    db: ReadDB,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query(alias="to")] = None,
    boot_counter: Annotated[int | None, Query(ge=0)] = None,
    max_gaps_per_boot: Annotated[int, Query(ge=0, le=10000)] = 100,
) -> IntegrityReport:
    """Integridad por arranque.

    ``from``/``to`` (tiempo del servidor) seleccionan los arranques con actividad en
    ese rango; las cifras de cada arranque son siempre del arranque completo.
    """
    start, end = require_aware("from", from_), require_aware("to", to)
    check_range(start, end)
    p: dict[str, Any] = {"node_id": node.node_id}
    boot_filter = ""
    if boot_counter is not None:
        boot_filter += " AND boot_counter = :boot"
        p["boot"] = boot_counter
    having: list[str] = []
    if start is not None:
        having.append("max(server_received_at) >= :start")
        p["start"] = start
    if end is not None:
        having.append("min(server_received_at) < :end")
        p["end"] = end

    boots = (
        await db.execute(
            text(
                f"""
                SELECT boot_counter, count(*) AS observed,
                       min(sample_sequence) AS first_seq, max(sample_sequence) AS last_seq,
                       min(server_received_at) AS started_at,
                       max(server_received_at) AS last_received_at,
                       count(*) FILTER (WHERE time_quality = 'SYNCED') AS q_synced,
                       count(*) FILTER (WHERE time_quality = 'UNSYNCED') AS q_unsynced,
                       count(*) FILTER (WHERE time_quality = 'NO_DEVICE_TIME') AS q_none,
                       count(*) FILTER (WHERE delivery_type = 'LIVE') AS d_live,
                       count(*) FILTER (WHERE delivery_type = 'BACKLOG') AS d_backlog
                FROM observations
                WHERE node_id = :node_id {boot_filter}
                GROUP BY boot_counter
                {("HAVING " + " AND ".join(having)) if having else ""}
                ORDER BY boot_counter
                """
            ),
            p,
        )
    ).all()
    boot_ids = [b.boot_counter for b in boots]
    p["boots"] = boot_ids

    receptions: dict[int, dict[str, int]] = defaultdict(dict)
    for r in await db.execute(
        text(
            """
            SELECT boot_counter, classification, count(*) AS n
            FROM raw_messages
            WHERE node_id = :node_id AND boot_counter = ANY(:boots)
              AND validation_status = 'ACCEPTED'
            GROUP BY boot_counter, classification
            """
        ),
        p,
    ):
        receptions[r.boot_counter][r.classification] = r.n

    gaps: dict[int, list[Gap]] = defaultdict(list)
    gaps_truncated: dict[int, bool] = defaultdict(bool)
    if max_gaps_per_boot > 0 and boot_ids:
        for r in await db.execute(
            text(
                """
                SELECT boot_counter, first_missing, last_missing, missing_count
                FROM (
                    SELECT m.*, row_number() OVER (PARTITION BY boot_counter
                                                   ORDER BY first_missing) AS rn
                    FROM missing_sequences m
                    WHERE m.node_id = :node_id AND m.boot_counter = ANY(:boots)
                ) g
                WHERE rn <= :lim + 1
                ORDER BY boot_counter, first_missing
                """
            ),
            {**p, "lim": max_gaps_per_boot},
        ):
            if len(gaps[r.boot_counter]) >= max_gaps_per_boot:
                gaps_truncated[r.boot_counter] = True
                continue
            gaps[r.boot_counter].append(
                Gap(
                    first_missing=r.first_missing,
                    last_missing=r.last_missing,
                    missing_count=r.missing_count,
                )
            )

    # Huecos detectados en su momento (SEQUENCE_GAP_DETECTED) que hoy tienen al menos
    # una secuencia recibida: se rellenaron (total o parcialmente) con OUT_OF_ORDER.
    filled: dict[int, list[Gap]] = defaultdict(list)
    regressions: set[int] = set()
    critical: dict[str, int] = {}
    if boot_ids:
        for r in await db.execute(
            text(
                """
                WITH ev AS (
                    SELECT e.occurred_at, e.event_type,
                           COALESCE((e.details ->> 'boot_counter')::bigint, o.boot_counter)
                               AS boot_counter,
                           COALESCE((e.details ->> 'from')::bigint,
                                    (e.details ->> 'first_missing')::bigint) AS g_from,
                           COALESCE((e.details ->> 'to')::bigint,
                                    (e.details ->> 'last_missing')::bigint) AS g_to
                    FROM audit_events e
                    LEFT JOIN observations o ON o.observation_id = e.observation_id
                    WHERE e.node_id = :node_id
                      AND e.event_type IN ('SEQUENCE_GAP_DETECTED', 'BOOT_REGRESSION')
                )
                SELECT ev.*,
                       (SELECT count(*) FROM observations x
                         WHERE x.node_id = :node_id AND x.boot_counter = ev.boot_counter
                           AND x.sample_sequence BETWEEN ev.g_from AND ev.g_to) AS now_present
                FROM ev
                WHERE ev.boot_counter = ANY(:boots)
                ORDER BY ev.occurred_at
                LIMIT 5000
                """
            ),
            p,
        ):
            if r.event_type == "BOOT_REGRESSION":
                regressions.add(r.boot_counter)
            elif r.g_from is not None and r.g_to is not None and r.now_present > 0:
                filled[r.boot_counter].append(
                    Gap(
                        first_missing=r.g_from,
                        last_missing=r.g_to,
                        missing_count=r.g_to - r.g_from + 1,
                        detected_at=utc_iso(r.occurred_at),
                    )
                )
        for r in await db.execute(
            text(
                """
                SELECT event_type, count(*) AS n FROM audit_events
                WHERE node_id = :node_id AND severity = 'CRITICAL'
                GROUP BY event_type
                """
            ),
            p,
        ):
            critical[r.event_type] = r.n

    # Firmware y motivo de reinicio declarados en la primera observación de cada arranque.
    boot_meta: dict[int, tuple[str | None, str | None]] = {}
    if boot_ids:
        for r in await db.execute(
            text(
                """
                SELECT f.boot_counter,
                       pj.j #>> '{node,firmware}' AS firmware,
                       pj.j #>> '{node,reset_reason}' AS reset_reason
                FROM unnest(CAST(:boots AS bigint[]), CAST(:firsts AS bigint[]))
                         AS f(boot_counter, first_seq)
                JOIN observations o
                  ON o.node_id = :node_id AND o.boot_counter = f.boot_counter
                 AND o.sample_sequence = f.first_seq
                JOIN raw_messages r ON r.raw_message_id = o.first_raw_message_id
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN r.validation_status = 'ACCEPTED'
                                THEN convert_from(r.payload, 'UTF8')::jsonb END AS j
                ) pj
                """
            ),
            {**p, "firsts": [b.first_seq for b in boots]},
        ):
            boot_meta[r.boot_counter] = (r.firmware, r.reset_reason)

    rejected = {
        r.rejection_code: r.n
        for r in await db.execute(
            text(
                """
                SELECT rejection_code, count(*) AS n FROM raw_messages
                WHERE node_id = :node_id AND validation_status = 'REJECTED'
                GROUP BY rejection_code
                """
            ),
            p,
        )
    }

    outages: list[ReceiverOutage] = []
    if boots:
        span_start = min(b.started_at for b in boots)
        span_end = max(b.last_received_at for b in boots)
        for r in await db.execute(
            text(
                """
                SELECT d.actor_id, d.occurred_at AS down_at,
                       d.details ->> 'reason' AS reason,
                       (SELECT min(c.occurred_at) FROM audit_events c
                         WHERE c.event_type = 'WORKER_CONNECTED' AND c.actor_id = d.actor_id
                           AND c.occurred_at > d.occurred_at) AS up_at
                FROM audit_events d
                WHERE d.event_type = 'WORKER_DISCONNECTED'
                  AND d.occurred_at <= :span_end
                ORDER BY d.occurred_at DESC
                LIMIT 1000
                """
            ),
            {"span_end": span_end},
        ):
            if r.up_at is not None and r.up_at < span_start:
                continue
            outages.append(
                ReceiverOutage(
                    from_=utc_iso(r.down_at) or "",
                    to=utc_iso(r.up_at),
                    receiver_id=r.actor_id,
                    reason=r.reason,
                )
            )
        outages.reverse()

    boot_reports: list[BootIntegrity] = []
    for b in boots:
        rc = receptions.get(b.boot_counter, {})
        fw, reset = boot_meta.get(b.boot_counter, (None, None))
        boot_reports.append(
            BootIntegrity(
                boot_counter=b.boot_counter,
                first_sequence=b.first_seq,
                last_sequence=b.last_seq,
                observed=b.observed,
                missing_count=b.last_seq + 1 - b.observed,
                gaps=gaps.get(b.boot_counter, []),
                gaps_truncated=gaps_truncated[b.boot_counter],
                filled_gaps=filled.get(b.boot_counter, []),
                duplicates=rc.get("DUPLICATED", 0),
                out_of_order=rc.get("OUT_OF_ORDER", 0),
                conflicts=rc.get("IDENTITY_CONFLICT", 0),
                gap_receptions=rc.get("GAP", 0),
                started_at=utc_iso(b.started_at) or "",
                last_received_at=utc_iso(b.last_received_at) or "",
                reset_reason=reset,
                firmware=fw,
                boot_regression=b.boot_counter in regressions,
                time_quality={
                    "SYNCED": b.q_synced,
                    "UNSYNCED": b.q_unsynced,
                    "NO_DEVICE_TIME": b.q_none,
                },
                delivery={"LIVE": b.d_live, "BACKLOG": b.d_backlog},
            )
        )

    totals = IntegrityTotals(
        observed=sum(b.observed for b in boot_reports),
        missing=sum(b.missing_count for b in boot_reports),
        duplicates=sum(b.duplicates for b in boot_reports),
        out_of_order=sum(b.out_of_order for b in boot_reports),
        conflicts=sum(b.conflicts for b in boot_reports),
        rejected=sum(rejected.values()),
        boots=len(boot_reports),
    )
    if totals.conflicts or any(b.boot_regression for b in boot_reports):
        status_ = "CRITICAL"
    elif totals.missing or totals.rejected:
        status_ = "DEGRADED"
    else:
        status_ = "OK"
    return IntegrityReport(
        node_id=node.node_id,
        generated_at=utc_iso(datetime.now(UTC)) or "",
        status=status_,
        totals=totals,
        boots=boot_reports,
        rejected_by_code=rejected,
        critical_events=critical,
        receiver_outages=outages,
        limitations=LIMITATIONS,
    )
