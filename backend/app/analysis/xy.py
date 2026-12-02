"""Y frente a X dentro de un nodo y marcas de integridad para dibujar sobre una gráfica.

- ``/nodes/{id}/xy``: pares (X, Y) tomados de la **misma observación**. Nunca se emparejan
  valores de observaciones distintas ni se interpolan. Si hay más pares que
  ``max_points``, se reduce por rejilla: se conserva una observación real (la primera
  por ``observation_id``) de cada celda ocupada y se informa cuántas había en ella.
- ``/nodes/{id}/marks``: observaciones del rango con recepciones ``DUPLICATED``,
  ``IDENTITY_CONFLICT`` u ``OUT_OF_ORDER``, para distinguirlas en la gráfica.
"""

# S608: SQL de fragmentos fijos; los valores del usuario van como parámetros.
# ruff: noqa: S608

from __future__ import annotations

import math
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

from app.queries.deps import Node, ReadDB
from app.queries.fields import fields_from_schema, parse_field, unit_from_name
from app.queries.params import TimeAxis, check_range, require_aware

from .explorer import numeric_expr
from .schemas import Mark, MarkKind, MarkList, XYField, XYSeries

router = APIRouter()

_TIME_COL = {TimeAxis.server: "o.server_received_at", TimeAxis.device: "o.device_utc"}
FromQ = Annotated[datetime | None, Query(alias="from", description="Inicio (incluido), con zona")]
ToQ = Annotated[datetime | None, Query(alias="to", description="Fin (excluido), con zona")]
MAX_MARKS = 5000


def _tcol(time_basis: TimeAxis) -> str:
    if time_basis is TimeAxis.sequence:
        raise HTTPException(422, detail="time_basis debe ser server o device")
    return _TIME_COL[time_basis]


def _range(
    tcol: str, start: datetime | None, end: datetime | None
) -> tuple[list[str], dict[str, Any]]:
    where = [f"{tcol} IS NOT NULL"]
    params: dict[str, Any] = {}
    if start is not None:
        where.append(f"{tcol} >= :start")
        params["start"] = start
    if end is not None:
        where.append(f"{tcol} < :end")
        params["end"] = end
    return where, params


async def _units(db: ReadDB, node: Any) -> dict[str, str | None]:
    schema = (
        await db.execute(
            text("SELECT data_schema FROM device_types WHERE device_type_id = :t AND version = :v"),
            {"t": node.device_type_id, "v": node.device_type_version},
        )
    ).scalar_one_or_none()
    return {f["path"]: f["unit"] for f in fields_from_schema(schema)}


def _upper(lo: float, hi: float) -> float:
    """Extremo superior abierto de width_bucket (el máximo cae en la última celda)."""
    return hi + max(abs(hi - lo), abs(hi), 1.0) * 1e-9


@router.get("/nodes/{node_id}/xy", response_model=XYSeries)
async def get_xy(
    node: Node,
    db: ReadDB,
    x: Annotated[str, Query(description="Campo del eje X (ruta con puntos dentro de data)")],
    y: Annotated[str, Query(description="Campo del eje Y (ruta con puntos dentro de data)")],
    from_: FromQ = None,
    to: ToQ = None,
    time_basis: TimeAxis = TimeAxis.server,
    max_points: Annotated[int, Query(ge=100, le=20000)] = 5000,
) -> XYSeries:
    """Dispersión Y frente a X con los valores de cada observación del rango."""
    px, py = parse_field(x), parse_field(y)
    tcol = _tcol(time_basis)
    start, end = require_aware("from", from_), require_aware("to", to)
    check_range(start, end)
    where, params = _range(tcol, start, end)
    where.insert(0, "o.node_id = :node_id")
    params.update(node_id=node.node_id, px=px, py=py)
    where_sql = " AND ".join(where)
    base = (
        f"SELECT {numeric_expr('px')} AS xv, {numeric_expr('py')} AS yv, o.boot_counter, "
        f"o.sample_sequence, o.observation_id, "
        f"(EXTRACT(EPOCH FROM {tcol}) * 1000)::bigint AS t_ms "
        f"FROM observations o WHERE {where_sql}"
    )
    stats = (
        await db.execute(
            text(
                f"""
                SELECT count(*) FILTER (WHERE xv IS NOT NULL AND yv IS NOT NULL) AS pairs,
                       count(*) FILTER (WHERE xv IS NULL OR yv IS NULL) AS incomplete,
                       min(xv) FILTER (WHERE yv IS NOT NULL) AS x0,
                       max(xv) FILTER (WHERE yv IS NOT NULL) AS x1,
                       min(yv) FILTER (WHERE xv IS NOT NULL) AS y0,
                       max(yv) FILTER (WHERE xv IS NOT NULL) AS y1
                FROM ({base}) s
                """
            ),
            params,
        )
    ).one()
    reduced = stats.pairs > max_points
    grid: int | None = None
    if not reduced:
        rows = (
            await db.execute(
                text(
                    f"SELECT xv, yv, boot_counter, sample_sequence, observation_id, t_ms, 1 AS n "
                    f"FROM ({base}) s WHERE xv IS NOT NULL AND yv IS NOT NULL "
                    "ORDER BY t_ms, observation_id"
                ),
                params,
            )
        ).all()
    else:
        grid = max(2, int(math.sqrt(max_points)))
        params.update(
            x0=stats.x0,
            x1=_upper(stats.x0, stats.x1),
            y0=stats.y0,
            y1=_upper(stats.y0, stats.y1),
            g=grid,
        )
        rows = (
            await db.execute(
                text(
                    f"""
                    WITH s AS (
                        SELECT *, width_bucket(xv, :x0, :x1, :g) AS bx,
                                  width_bucket(yv, :y0, :y1, :g) AS by
                        FROM ({base}) b WHERE xv IS NOT NULL AND yv IS NOT NULL
                    ),
                    c AS (
                        SELECT DISTINCT ON (bx, by) xv, yv, boot_counter, sample_sequence,
                               observation_id, t_ms,
                               count(*) OVER (PARTITION BY bx, by) AS n
                        FROM s ORDER BY bx, by, observation_id
                    )
                    SELECT * FROM c ORDER BY t_ms, observation_id
                    """
                ),
                params,
            )
        ).all()
    units = await _units(db, node)
    return XYSeries(
        node_id=node.node_id,
        x=XYField(path=x, unit=units.get(x) or unit_from_name(x)),
        y=XYField(path=y, unit=units.get(y) or unit_from_name(y)),
        time_basis=time_basis.value,
        total_pairs=stats.pairs,
        incomplete=stats.incomplete,
        reduced=reduced,
        reduction="grid" if reduced else None,
        grid=grid,
        points=[
            (r.xv, r.yv, r.boot_counter, r.sample_sequence, r.observation_id, r.t_ms, r.n)
            for r in rows
        ],
    )


@router.get("/nodes/{node_id}/marks", response_model=MarkList)
async def get_marks(
    node: Node,
    db: ReadDB,
    from_: FromQ = None,
    to: ToQ = None,
    time_basis: TimeAxis = TimeAxis.server,
) -> MarkList:
    """Identidades del rango que llegaron repetidas, en conflicto o fuera de orden.

    El instante es el de la observación canónica (en el reloj pedido), para que la marca
    caiga sobre su punto de la serie.
    """
    tcol = _tcol(time_basis)
    start, end = require_aware("from", from_), require_aware("to", to)
    check_range(start, end)
    where, params = _range(tcol, start, end)
    where += [
        "r.node_id = :node_id",
        "r.validation_status = 'ACCEPTED'",
        "r.classification IN ('DUPLICATED', 'IDENTITY_CONFLICT', 'OUT_OF_ORDER')",
    ]
    if time_basis is TimeAxis.server and start is not None:
        # Una recepción repetida llega después de la canónica: acota el índice parcial.
        where.append("r.server_received_at >= :start")
    params["node_id"] = node.node_id
    rows = (
        await db.execute(
            text(
                f"""
                SELECT (EXTRACT(EPOCH FROM {tcol}) * 1000)::bigint AS t_ms, o.boot_counter,
                       o.sample_sequence, o.observation_id, r.classification AS kind,
                       count(*) AS n
                FROM raw_messages r JOIN observations o ON o.observation_id = r.observation_id
                WHERE {" AND ".join(where)}
                GROUP BY 1, 2, 3, 4, 5
                ORDER BY 1, 4, 5
                LIMIT :lim
                """
            ),
            {**params, "lim": MAX_MARKS + 1},
        )
    ).all()
    return MarkList(
        node_id=node.node_id,
        time_basis=time_basis.value,
        items=[
            Mark(
                t_ms=r.t_ms,
                boot_counter=r.boot_counter,
                sample_sequence=r.sample_sequence,
                observation_id=r.observation_id,
                kind=MarkKind(r.kind),
                count=r.n,
            )
            for r in rows[:MAX_MARKS]
        ],
        truncated=len(rows) > MAX_MARKS,
    )
