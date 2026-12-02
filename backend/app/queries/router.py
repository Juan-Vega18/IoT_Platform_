"""Endpoints REST de solo lectura de la plataforma metrológica.

Montaje: ``app.include_router(router, prefix="/api/v1")``.

Reglas comunes:
- Cada consulta va en una transacción ``READ ONLY`` con ``statement_timeout``.
- Cada nodo se resuelve con ``get_node_scope``: si el usuario no tiene rol en el
  tenant del nodo, la respuesta es 404 (no se revela su existencia).
- Los tiempos se devuelven en RFC 3339 UTC con microsegundos y ``Z``.
- Nada se reescribe sobre la evidencia: ``device_utc_raw`` y los bytes crudos se
  entregan tal como se guardaron.
"""

# S608: el SQL se compone solo con fragmentos fijos de este paquete (columnas y
# condiciones elegidas de tablas cerradas); todo valor del usuario va como parámetro.
# ruff: noqa: S608

from __future__ import annotations

import base64
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import text

from . import convert
from .cursor import decode_cursor, encode_cursor
from .deps import Node, NodeScope, ReadDB, User, get_node_scope, user_can_read_tenant
from .export import router as export_router
from .fields import fields_from_sample, fields_from_schema, parse_field, unit_from_name
from .integrity import router as integrity_router
from .params import (
    Classification,
    DeliveryType,
    SortOrder,
    TimeAxis,
    TimeQuality,
    ValidationStatus,
    check_range,
    require_aware,
    utc_iso,
)
from .schemas import (
    AggregateBucket,
    AggregateResponse,
    AuditEventPage,
    Field_,
    GapPage,
    GapRow,
    ObservationDetail,
    ObservationPage,
    RawMessageDetail,
    RawMessagePage,
    Reception,
    Series,
    SeriesBoot,
    SeriesGap,
)
from .series import (
    OBSERVATION_COLUMNS,
    RECEPTION_COLUMNS,
    SeriesFilter,
    keyset_sql,
    row_key,
)

router = APIRouter(tags=["consultas"])
router.include_router(integrity_router)
router.include_router(export_router)

FromQ = Annotated[datetime | None, Query(alias="from", description="Inicio (incluido), con zona")]
ToQ = Annotated[datetime | None, Query(alias="to", description="Fin (excluido), con zona")]
TimeBasisQ = Annotated[
    TimeAxis,
    Query(
        description="Reloj que ordena y filtra: server, device (excluye NO_DEVICE_TIME) o sequence"
    ),
]


# --------------------------------------------------------------------------- tenants


async def _user_tenants(db: ReadDB, user: Any) -> list[str] | None:
    """Tenants legibles por el usuario; ``None`` = administrador de plataforma (todos)."""
    if bool(getattr(user, "is_platform_admin", False)):
        return None
    rows = await db.execute(
        text(
            """
            SELECT m.tenant_id FROM tenant_members m JOIN users u ON u.user_id = m.user_id
            WHERE m.user_id = :user_id AND u.is_active
              AND m.role IN ('viewer', 'operator', 'owner')
            """
        ),
        {"user_id": int(getattr(user, "user_id", -1))},
    )
    return [r[0] for r in rows]


# --------------------------------------------------------------------------- campos


@router.get("/nodes/{node_id}/fields", response_model=list[Field_])
async def list_fields(node: Node, db: ReadDB) -> list[Field_]:
    """Campos numéricos de ``data`` para graficar.

    Se toman del JSON Schema del tipo de dispositivo del nodo; si el esquema deja
    objetos abiertos, se completan con las hojas numéricas de la última observación
    (marcadas en ``description``).
    """
    schema = (
        await db.execute(
            text("SELECT data_schema FROM device_types WHERE device_type_id = :t AND version = :v"),
            {"t": node.device_type_id, "v": node.device_type_version},
        )
    ).scalar_one_or_none()
    fields = fields_from_schema(schema)
    known = {f["path"] for f in fields}
    last = (
        await db.execute(
            text(
                """
                SELECT data FROM observations WHERE node_id = :n
                ORDER BY server_received_at DESC, observation_id DESC LIMIT 1
                """
            ),
            {"n": node.node_id},
        )
    ).scalar_one_or_none()
    fields += [f for f in fields_from_sample(last) if f["path"] not in known]
    return [Field_(**f) for f in fields]


# --------------------------------------------------------------------------- observaciones


@router.get("/nodes/{node_id}/observations", response_model=ObservationPage)
async def list_observations(
    node: Node,
    db: ReadDB,
    from_: FromQ = None,
    to: ToQ = None,
    time_basis: TimeBasisQ = TimeAxis.server,
    order: SortOrder = SortOrder.desc,
    boot_counter: Annotated[int | None, Query(ge=0)] = None,
    from_sequence: Annotated[int | None, Query(ge=0)] = None,
    to_sequence: Annotated[int | None, Query(ge=0)] = None,
    time_quality: Annotated[list[TimeQuality] | None, Query()] = None,
    delivery_type: DeliveryType | None = None,
    include_data: bool = True,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    cursor: str | None = None,
) -> ObservationPage:
    """Observaciones canónicas de un nodo, paginadas por cursor (keyset).

    El orden es total: ``(eje, observation_id)`` o ``(boot_counter, sample_sequence)``.
    """
    flt = SeriesFilter(
        node_id=node.node_id,
        axis=time_basis,
        order=order,
        start=require_aware("from", from_),
        end=require_aware("to", to),
        boot_counter=boot_counter,
        from_sequence=from_sequence,
        to_sequence=to_sequence,
        time_quality=time_quality or [],
        delivery_type=delivery_type,
    )
    check_range(flt.start, flt.end)
    flt.validate()
    after = decode_cursor(cursor, flt.fingerprint(), 2) if cursor else None
    data_col = ", o.data" if include_data else ", NULL::jsonb AS data"
    sql, params = keyset_sql(
        flt,
        after=after,
        limit=limit + 1,
        select=OBSERVATION_COLUMNS + data_col + "," + RECEPTION_COLUMNS,
    )
    rows = (await db.execute(text(sql), params)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        encode_cursor(row_key(time_basis, rows[-1]), flt.fingerprint()) if more and rows else None
    )
    return ObservationPage(
        items=[convert.observation(r, include_data=include_data) for r in rows],
        next_cursor=next_cursor,
        time_basis=time_basis.value,
        order=order.value,
        limit=limit,
    )


@router.get("/observations/{observation_id}", response_model=ObservationDetail)
async def get_observation(observation_id: int, user: User, db: ReadDB) -> ObservationDetail:
    """Una observación con todas las recepciones enlazadas a su identidad."""
    node_id = (
        await db.execute(
            text("SELECT node_id FROM observations WHERE observation_id = :id"),
            {"id": observation_id},
        )
    ).scalar_one_or_none()
    if node_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Observación no encontrada")
    await get_node_scope(node_id, user, db)  # 404 si es de otro tenant
    row = (
        await db.execute(
            text(
                f"SELECT {OBSERVATION_COLUMNS}, o.data, {RECEPTION_COLUMNS} "
                "FROM observations o WHERE o.observation_id = :id"
            ),
            {"id": observation_id},
        )
    ).one()
    max_receptions = 1000
    receptions = (
        await db.execute(
            text(
                """
                SELECT raw_message_id, server_received_at, receiver_id, broker_id, mqtt_dup,
                       mqtt_retain, payload_sha256, payload_size, classification
                FROM raw_messages WHERE observation_id = :id
                ORDER BY server_received_at, raw_message_id
                LIMIT :lim
                """
            ),
            {"id": observation_id, "lim": max_receptions + 1},
        )
    ).all()
    base = convert.observation(row).model_dump()
    return ObservationDetail(
        **base,
        reception_list=[
            Reception(
                raw_message_id=r.raw_message_id,
                server_received_at=utc_iso(r.server_received_at) or "",
                receiver_id=r.receiver_id,
                broker_id=r.broker_id,
                mqtt_dup=r.mqtt_dup,
                mqtt_retain=r.mqtt_retain,
                payload_sha256=convert.hexb(r.payload_sha256) or "",
                payload_size=r.payload_size,
                classification=r.classification,
            )
            for r in receptions[:max_receptions]
        ],
        reception_list_truncated=len(receptions) > max_receptions,
    )


# --------------------------------------------------------------------------- series y agregados

_TIME_COL = {TimeAxis.server: "o.server_received_at", TimeAxis.device: "o.device_utc"}
_NUMERIC_VALUE = (
    "CASE WHEN jsonb_typeof(o.data #> CAST(:path AS text[])) = 'number' "
    "THEN (o.data #>> CAST(:path AS text[]))::double precision END"
)


def _time_basis_for_values(time_basis: TimeAxis) -> str:
    if time_basis is TimeAxis.sequence:
        raise HTTPException(
            422,
            detail="Series y agregados son temporales: time_basis debe ser server o device",
        )
    return _TIME_COL[time_basis]


@router.get("/nodes/{node_id}/series", response_model=Series)
async def get_series(
    node: Node,
    db: ReadDB,
    field: Annotated[str, Query(description="Ruta con puntos dentro de data")],
    from_: FromQ = None,
    to: ToQ = None,
    time_basis: TimeBasisQ = TimeAxis.server,
    max_points: Annotated[int, Query(ge=100, le=20000)] = 4000,
) -> Series:
    """Serie temporal de un campo. Cada punto conserva su identidad.

    Si hay más observaciones que ``max_points`` se reduce por cubetas de tiempo
    conservando, en cada cubeta, la observación real con el mínimo y la del máximo
    (``downsampled=true``, ``reduction="minmax"``). Nunca se interpola. ``null``
    significa que el nodo envió null o un valor no numérico, no un hueco.
    """
    path = parse_field(field)
    tcol = _time_basis_for_values(time_basis)
    start, end = require_aware("from", from_), require_aware("to", to)
    check_range(start, end)
    where = ["o.node_id = :node_id", f"{tcol} IS NOT NULL"]
    params: dict[str, Any] = {"node_id": node.node_id, "path": path}
    if start is not None:
        where.append(f"{tcol} >= :start")
        params["start"] = start
    if end is not None:
        where.append(f"{tcol} < :end")
        params["end"] = end
    where_sql = " AND ".join(where)

    stats = (
        await db.execute(
            text(
                f"SELECT count(*), min({tcol}), max({tcol}) FROM observations o WHERE {where_sql}"
            ),
            params,
        )
    ).one()
    total, t_min, t_max = stats
    select = (
        f"(EXTRACT(EPOCH FROM {tcol}) * 1000)::bigint AS t_ms, {_NUMERIC_VALUE} AS v, "
        "o.boot_counter, o.sample_sequence, o.observation_id"
    )
    downsampled = total > max_points
    if not downsampled:
        rows = (
            await db.execute(
                text(
                    f"SELECT {select} FROM observations o WHERE {where_sql} "
                    f"ORDER BY {tcol}, o.observation_id"
                ),
                params,
            )
        ).all()
    else:
        lo = start or t_min
        hi = end or t_max
        n_buckets = max(1, max_points // 2)
        params.update(lo=lo, hi=hi, nb=n_buckets)
        rows = (
            await db.execute(
                text(
                    f"""
                    WITH s AS (
                        SELECT {select}, {tcol} AS ts,
                               width_bucket(EXTRACT(EPOCH FROM {tcol}),
                                            EXTRACT(EPOCH FROM CAST(:lo AS timestamptz)),
                                            EXTRACT(EPOCH FROM CAST(:hi AS timestamptz))
                                              + 1e-6,
                                            :nb) AS b
                        FROM observations o WHERE {where_sql}
                    ),
                    r AS (
                        SELECT s.*,
                          row_number() OVER (PARTITION BY b ORDER BY v ASC NULLS LAST,
                                             ts, observation_id) AS rn_min,
                          row_number() OVER (PARTITION BY b ORDER BY v DESC NULLS LAST,
                                             ts, observation_id) AS rn_max
                        FROM s
                    )
                    SELECT t_ms, v, boot_counter, sample_sequence, observation_id
                    FROM r WHERE rn_min = 1 OR rn_max = 1
                    ORDER BY ts, observation_id
                    """
                ),
                params,
            )
        ).all()
    boots = (
        await db.execute(
            text(
                f"""
                SELECT o.boot_counter, (EXTRACT(EPOCH FROM min({tcol})) * 1000)::bigint
                FROM observations o WHERE {where_sql}
                GROUP BY o.boot_counter ORDER BY 2
                """
            ),
            params,
        )
    ).all()
    # Huecos que cierra una observación del rango: para cada observación se busca su
    # predecesora real en el arranque (lag dentro del rango y, para la primera del rango,
    # una búsqueda por índice). Es lo mismo que missing_sequences pero sin recorrer el
    # arranque entero. Las pérdidas finales de un arranque no tienen observación que las
    # cierre y no aparecen (ADR-004 §3, punto ciego).
    max_gaps = 5000
    gap_rows = (
        await db.execute(
            text(
                f"""
                WITH s AS (
                    SELECT o.boot_counter, o.sample_sequence AS seq, {tcol} AS t,
                           lag(o.sample_sequence) OVER w AS ps, lag({tcol}) OVER w AS pt
                    FROM observations o WHERE {where_sql}
                    WINDOW w AS (PARTITION BY o.boot_counter ORDER BY o.sample_sequence)
                ),
                g AS (
                    SELECT s.boot_counter, s.seq, s.t,
                           COALESCE(s.ps, pv.sample_sequence) AS ps,
                           CASE WHEN s.ps IS NOT NULL THEN s.pt ELSE pv.t END AS pt
                    FROM s
                    LEFT JOIN LATERAL (
                        SELECT y.sample_sequence, {tcol.replace("o.", "y.")} AS t
                        FROM observations y
                        WHERE s.ps IS NULL AND y.node_id = :node_id
                          AND y.boot_counter = s.boot_counter AND y.sample_sequence < s.seq
                        ORDER BY y.sample_sequence DESC LIMIT 1
                    ) pv ON true
                    WHERE s.ps IS NULL OR s.seq - s.ps > 1
                )
                SELECT boot_counter, COALESCE(ps + 1, 0) AS first_missing, seq - 1 AS last_missing,
                       seq - COALESCE(ps, -1) - 1 AS missing_count,
                       (EXTRACT(EPOCH FROM pt) * 1000)::bigint AS from_t,
                       (EXTRACT(EPOCH FROM t) * 1000)::bigint AS to_t
                FROM g WHERE seq - COALESCE(ps, -1) > 1
                ORDER BY boot_counter, first_missing
                LIMIT :max_gaps
                """
            ),
            {**params, "max_gaps": max_gaps + 1},
        )
    ).all()
    schema_fields = {
        f["path"]: f
        for f in fields_from_schema(
            (
                await db.execute(
                    text(
                        "SELECT data_schema FROM device_types "
                        "WHERE device_type_id = :t AND version = :v"
                    ),
                    {"t": node.device_type_id, "v": node.device_type_version},
                )
            ).scalar_one_or_none()
        )
    }
    fdesc = schema_fields.get(field) or {
        "path": field,
        "type": "number",
        "unit": unit_from_name(field),
        "description": None,
    }
    return Series(
        node_id=node.node_id,
        field=Field_(**fdesc),
        time_basis=time_basis.value,
        downsampled=downsampled,
        reduction="minmax" if downsampled else None,
        total_points=total,
        points=[(r.t_ms, r.v, r.boot_counter, r.sample_sequence, r.observation_id) for r in rows],
        boots=[SeriesBoot(boot_counter=b[0], first_t_ms=b[1]) for b in boots],
        gaps=[
            SeriesGap(
                boot_counter=g.boot_counter,
                from_seq=g.first_missing,
                to_seq=g.last_missing,
                missing_count=g.missing_count,
                from_t_ms=g.from_t,
                to_t_ms=g.to_t,
            )
            for g in gap_rows[:max_gaps]
        ],
        gaps_truncated=len(gap_rows) > max_gaps,
    )


MAX_BUCKETS = 50_000


@router.get("/nodes/{node_id}/aggregates", response_model=AggregateResponse)
async def get_aggregates(
    node: Node,
    db: ReadDB,
    field: Annotated[str, Query(description="Ruta con puntos dentro de data")],
    window_seconds: Annotated[float, Query(gt=0, le=366 * 86400)],
    from_: Annotated[datetime, Query(alias="from")],
    to: Annotated[datetime, Query(alias="to")],
    time_basis: TimeBasisQ = TimeAxis.server,
) -> AggregateResponse:
    """min, max, media y desviación típica de un campo por ventana fija.

    Ventanas ``[origen + k·w, origen + (k+1)·w)`` con origen en ``from``. Las ventanas
    sin observaciones no aparecen. Solo cuentan valores JSON numéricos; ``n_numeric``
    frente a ``n_observations`` muestra cuántos venían null o no numéricos.
    """
    path = parse_field(field)
    tcol = _time_basis_for_values(time_basis)
    start, end = require_aware("from", from_), require_aware("to", to)
    assert start is not None and end is not None
    check_range(start, end)
    n = (end - start).total_seconds() / window_seconds
    if n > MAX_BUCKETS:
        raise HTTPException(
            422,
            detail=f"Demasiadas ventanas ({int(n)} > {MAX_BUCKETS}); aumenta window_seconds",
        )
    rows = (
        await db.execute(
            text(
                f"""
                SELECT date_bin(make_interval(secs => :w), {tcol}, CAST(:start AS timestamptz))
                         AS bucket,
                       count(*) AS n_obs, count(v) AS n_num,
                       min(v) AS vmin, max(v) AS vmax, avg(v) AS vmean, stddev_samp(v) AS vstd,
                       min({tcol}) AS first_at, max({tcol}) AS last_at,
                       count(*) FILTER (WHERE time_quality = 'SYNCED') AS q_synced,
                       count(*) FILTER (WHERE time_quality = 'UNSYNCED') AS q_unsynced,
                       count(*) FILTER (WHERE time_quality = 'NO_DEVICE_TIME') AS q_none
                FROM (
                    SELECT {tcol}, o.time_quality, {_NUMERIC_VALUE} AS v
                    FROM observations o
                    WHERE o.node_id = :node_id AND {tcol} >= :start AND {tcol} < :end
                ) o
                GROUP BY bucket ORDER BY bucket
                """
            ),
            {
                "w": window_seconds,
                "start": start,
                "end": end,
                "node_id": node.node_id,
                "path": path,
            },
        )
    ).all()
    from datetime import timedelta

    w = timedelta(seconds=window_seconds)
    return AggregateResponse(
        node_id=node.node_id,
        field=field,
        time_basis=time_basis.value,
        window_seconds=window_seconds,
        start=utc_iso(start) or "",
        end=utc_iso(end) or "",
        buckets=[
            AggregateBucket(
                bucket_start=utc_iso(r.bucket) or "",
                bucket_end=utc_iso(min(r.bucket + w, end)) or "",
                n_observations=r.n_obs,
                n_numeric=r.n_num,
                min=r.vmin,
                max=r.vmax,
                mean=r.vmean,
                stddev=r.vstd,
                first_at=utc_iso(r.first_at) or "",
                last_at=utc_iso(r.last_at) or "",
                time_quality={
                    "SYNCED": r.q_synced,
                    "UNSYNCED": r.q_unsynced,
                    "NO_DEVICE_TIME": r.q_none,
                },
            )
            for r in rows
        ],
        note=(
            "Calculado al vuelo sobre observaciones canónicas (sin duplicados ni conflictos). "
            "Con time_basis=device se excluyen las observaciones NO_DEVICE_TIME."
        ),
    )


# --------------------------------------------------------------------------- huecos


@router.get("/nodes/{node_id}/gaps", response_model=GapPage)
async def list_gaps(
    node: Node,
    db: ReadDB,
    boot_counter: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    cursor: str | None = None,
) -> GapPage:
    """Huecos actuales (vista ``missing_sequences``), por ``(boot_counter, first_missing)``."""
    filters = {"node": node.node_id, "boot": boot_counter}
    params: dict[str, Any] = {"node_id": node.node_id, "limit": limit + 1}
    where = ["node_id = :node_id"]
    if boot_counter is not None:
        where.append("boot_counter = :boot")
        params["boot"] = boot_counter
    if cursor:
        params["a1"], params["a2"] = decode_cursor(cursor, filters, 2)
        where.append("(boot_counter, first_missing) > (:a1, :a2)")
    rows = (
        await db.execute(
            text(
                "SELECT boot_counter, first_missing, last_missing, missing_count "
                f"FROM missing_sequences WHERE {' AND '.join(where)} "
                "ORDER BY boot_counter, first_missing LIMIT :limit"
            ),
            params,
        )
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return GapPage(
        items=[
            GapRow(
                boot_counter=r.boot_counter,
                first_missing=r.first_missing,
                last_missing=r.last_missing,
                missing_count=r.missing_count,
            )
            for r in rows
        ],
        next_cursor=(
            encode_cursor((rows[-1].boot_counter, rows[-1].first_missing), filters)
            if more and rows
            else None
        ),
        limit=limit,
    )


# --------------------------------------------------------------------------- auditoría


@router.get("/audit-events", response_model=AuditEventPage)
async def list_audit_events(
    user: User,
    db: ReadDB,
    node_id: str | None = None,
    severity: Annotated[str | None, Query(pattern="^(INFO|WARNING|CRITICAL)$")] = None,
    event_type: str | None = None,
    from_: FromQ = None,
    to: ToQ = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    cursor: str | None = None,
) -> AuditEventPage:
    """Eventos de auditoría visibles para el usuario, más recientes primero.

    Visibles: los de nodos o tenants donde el usuario tiene rol. Los eventos de
    plataforma sin tenant ni nodo (p. ej. ``WORKER_CONNECTED``) solo los ve un
    administrador de plataforma; el informe de integridad expone sus ventanas.
    """
    start, end = require_aware("from", from_), require_aware("to", to)
    check_range(start, end)
    params: dict[str, Any] = {"limit": limit + 1}
    where: list[str] = []
    if node_id is not None:
        await get_node_scope(node_id, user, db)
        where.append("e.node_id = :node_id")
        params["node_id"] = node_id
    else:
        tenants = await _user_tenants(db, user)
        if tenants is not None:
            where.append(
                "(e.tenant_id = ANY(:tenants) OR e.node_id IN "
                "(SELECT n.node_id FROM nodes n WHERE n.tenant_id = ANY(:tenants)))"
            )
            params["tenants"] = tenants
    if severity:
        where.append("e.severity = :severity")
        params["severity"] = severity
    if event_type:
        where.append("e.event_type = :event_type")
        params["event_type"] = event_type
    if start:
        where.append("e.occurred_at >= :start")
        params["start"] = start
    if end:
        where.append("e.occurred_at < :end")
        params["end"] = end
    filters = {
        "node": node_id,
        "sev": severity,
        "type": event_type,
        "from": start,
        "to": end,
    }
    if cursor:
        params["a1"], params["a2"] = decode_cursor(cursor, filters, 2)
        where.append("(e.occurred_at, e.audit_event_id) < (:a1, :a2)")
    rows = (
        await db.execute(
            text(
                "SELECT e.* FROM audit_events e "
                + (f"WHERE {' AND '.join(where)} " if where else "")
                + "ORDER BY e.occurred_at DESC, e.audit_event_id DESC LIMIT :limit"
            ),
            params,
        )
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return AuditEventPage(
        items=[convert.audit_event(r) for r in rows],
        next_cursor=(
            encode_cursor((rows[-1].occurred_at, rows[-1].audit_event_id), filters)
            if more and rows
            else None
        ),
        limit=limit,
    )


# --------------------------------------------------------------------------- evidencia cruda

# Tenant de una fila cruda: el del nodo registrado; si el nodo no existe o no se pudo
# leer (rechazos), el segmento {tenant_id} del topic iot/v1/{tenant}/{node}/...
_RAW_TENANT = (
    "COALESCE((SELECT n.tenant_id FROM nodes n WHERE n.node_id = r.node_id), "
    "CASE WHEN r.topic LIKE 'iot/v%/%' THEN split_part(r.topic, '/', 3) END)"
)


@router.get("/raw-messages", response_model=RawMessagePage)
async def list_raw_messages(
    user: User,
    db: ReadDB,
    node_id: str | None = None,
    validation_status: ValidationStatus | None = None,
    classification: Classification | None = None,
    boot_counter: Annotated[int | None, Query(ge=0)] = None,
    sample_sequence: Annotated[int | None, Query(ge=0)] = None,
    from_: FromQ = None,
    to: ToQ = None,
    order: SortOrder = SortOrder.desc,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    cursor: str | None = None,
) -> RawMessagePage:
    """Recepciones (sin bytes) por ``server_received_at``. Los bytes: ``/raw-messages/{id}``."""
    start, end = require_aware("from", from_), require_aware("to", to)
    check_range(start, end)
    params: dict[str, Any] = {"limit": limit + 1}
    where: list[str] = []
    tenants: list[str] | None = None
    if node_id is not None:
        await get_node_scope(node_id, user, db)
        params["node_id"] = node_id
    else:
        tenants = await _user_tenants(db, user)
        if tenants is not None:
            params["tenants"] = tenants
    if validation_status:
        where.append("r.validation_status = :vs")
        params["vs"] = validation_status.value
    if classification:
        where.append("r.classification = :cl")
        params["cl"] = classification.value
    if boot_counter is not None:
        where.append("r.boot_counter = :boot")
        params["boot"] = boot_counter
    if sample_sequence is not None:
        where.append("r.sample_sequence = :seq")
        params["seq"] = sample_sequence
    if start:
        where.append("r.server_received_at >= :start")
        params["start"] = start
    if end:
        where.append("r.server_received_at < :end")
        params["end"] = end
    filters = {
        "node": node_id,
        "vs": validation_status,
        "cl": classification,
        "boot": boot_counter,
        "seq": sample_sequence,
        "from": start,
        "to": end,
        "order": order.value,
    }
    op, direction = (">", "ASC") if order is SortOrder.asc else ("<", "DESC")
    if cursor:
        params["a1"], params["a2"] = decode_cursor(cursor, filters, 2)
        where.append(f"(r.server_received_at, r.raw_message_id) {op} (:a1, :a2)")
    order_by = f"ORDER BY server_received_at {direction}, raw_message_id {direction}"
    cond = " AND ".join(where) if where else "true"
    if node_id is not None:
        sql = (
            f"SELECT {convert.RAW_COLUMNS} FROM raw_messages r "
            f"WHERE r.node_id = :node_id AND {cond} "
            f"ORDER BY r.server_received_at {direction}, r.raw_message_id {direction} LIMIT :limit"
        )
    else:
        # Una consulta acotada por índice por cada nodo visible (LATERAL), más los rechazos
        # cuyo nodo no está registrado (tenant según el topic), y se mezclan. Un filtro
        # global por tenant obligaba a recorrer la tabla entera (19 s en el banco).
        node_filter = "WHERE n.tenant_id = ANY(:tenants)" if tenants is not None else ""
        topic_filter = (
            "AND CASE WHEN r.topic LIKE 'iot/v%/%' THEN split_part(r.topic, '/', 3) END "
            "= ANY(:tenants)"
            if tenants is not None
            else ""
        )
        sql = f"""
            SELECT * FROM (
                SELECT x.* FROM nodes n CROSS JOIN LATERAL (
                    SELECT {convert.RAW_COLUMNS} FROM raw_messages r
                    WHERE r.node_id = n.node_id AND {cond}
                    ORDER BY r.server_received_at {direction}, r.raw_message_id {direction}
                    LIMIT :limit
                ) x
                {node_filter}
                UNION ALL
                SELECT {convert.RAW_COLUMNS} FROM raw_messages r
                WHERE r.validation_status = 'REJECTED'
                  AND NOT EXISTS (SELECT 1 FROM nodes n2 WHERE n2.node_id = r.node_id)
                  {topic_filter} AND {cond}
            ) u
            {order_by} LIMIT :limit
        """
    rows = (await db.execute(text(sql), params)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return RawMessagePage(
        items=[convert.raw_message(r) for r in rows],
        next_cursor=(
            encode_cursor((rows[-1].server_received_at, rows[-1].raw_message_id), filters)
            if more and rows
            else None
        ),
        limit=limit,
    )


async def _load_raw(db: ReadDB, user: Any, raw_message_id: int) -> Any:
    row = (
        await db.execute(
            text(
                f"""
                SELECT {convert.RAW_COLUMNS}, r.payload,
                       sha256(r.payload) AS computed_sha256,
                       octet_length(r.payload) AS computed_size,
                       {_RAW_TENANT} AS tenant_id,
                       o.observation_sha256, o.first_raw_message_id
                FROM raw_messages r
                LEFT JOIN observations o ON o.observation_id = r.observation_id
                WHERE r.raw_message_id = :id
                """
            ),
            {"id": raw_message_id},
        )
    ).first()
    if row is None or not await user_can_read_tenant(db, user, row.tenant_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Mensaje crudo no encontrado")
    return row


@router.get("/raw-messages/{raw_message_id}", response_model=RawMessageDetail)
async def get_raw_message(raw_message_id: int, user: User, db: ReadDB) -> RawMessageDetail:
    """Una recepción con sus **bytes exactos** (base64) y la verificación de su SHA-256.

    ``integrity.computed_sha256`` lo recalcula PostgreSQL sobre los bytes guardados en
    esta misma consulta; ``sha256_matches=false`` indicaría corrupción del almacenamiento.
    """
    row = await _load_raw(db, user, raw_message_id)
    payload = bytes(row.payload)
    try:
        as_text: str | None = payload.decode("utf-8")
    except UnicodeDecodeError:
        as_text = None
    stored, computed = bytes(row.payload_sha256), bytes(row.computed_sha256)
    canonical = (
        row.first_raw_message_id
        if row.first_raw_message_id is not None and row.first_raw_message_id != row.raw_message_id
        else None
    )
    return RawMessageDetail(
        **convert.raw_fields(row),
        payload_base64=base64.b64encode(payload).decode(),
        payload_utf8=as_text,
        observation_sha256=convert.hexb(row.observation_sha256),
        canonical_raw_message_id=canonical,
        integrity={
            "stored_sha256": stored.hex(),
            "computed_sha256": computed.hex(),
            "sha256_matches": stored == computed,
            "stored_size": row.payload_size,
            "computed_size": row.computed_size,
            "size_matches": row.payload_size == row.computed_size,
        },
    )


@router.get(
    "/raw-messages/{raw_message_id}/payload",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def get_raw_payload(raw_message_id: int, user: User, db: ReadDB) -> Response:
    """Los bytes exactos recibidos, sin transformar.

    Cabeceras: ``Repr-Digest: sha-256=:<base64>:`` (RFC 9530) con el hash **guardado**,
    ``X-Payload-SHA256`` (hex, guardado) y ``X-Payload-SHA256-Verified`` (``true`` si el
    hash recalculado ahora coincide con el guardado).
    """
    row = await _load_raw(db, user, raw_message_id)
    stored = bytes(row.payload_sha256)
    return Response(
        content=bytes(row.payload),
        media_type="application/octet-stream",
        headers={
            "Repr-Digest": f"sha-256=:{base64.b64encode(stored).decode()}:",
            "X-Payload-SHA256": stored.hex(),
            "X-Payload-SHA256-Verified": str(stored == bytes(row.computed_sha256)).lower(),
            "X-Raw-Message-Id": str(row.raw_message_id),
            "Content-Disposition": f'attachment; filename="raw-{row.raw_message_id}.bin"',
            "Cache-Control": "private, no-store",
        },
    )


__all__ = ["router", "NodeScope"]
