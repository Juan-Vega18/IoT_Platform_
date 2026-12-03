"""Explorador de consultas: varios nodos, rango, arranque, clasificación, calidad temporal y
condiciones sobre los valores de ``data``. Con exportación reproducible (CSV o NDJSON).

Garantías (las mismas que ``app.queries``):

- Solo lectura, ``REPEATABLE READ, READ ONLY`` y ``statement_timeout``.
- Cada nodo pedido se autoriza; si uno no es visible, 404 (no se revela que existe).
- Una fila = una observación canónica, con su identidad, sus tiempos por separado, la
  clasificación de su recepción canónica, cuántas veces llegó y si tuvo conflictos.
- Los valores salen tal cual de ``data`` (sin convertir unidades ni redondear).
- La consulta canónica y su SHA-256 viajan con cada respuesta y cada exportación.
- Una exportación que supera ``max_rows`` responde 413: nunca hay archivos parciales.
"""

# S608: el SQL se compone solo con fragmentos fijos de este módulo; los valores del
# usuario (rutas de campos incluidas) van siempre como parámetros enlazados.
# ruff: noqa: S608

from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import text

from app.queries.convert import hexb
from app.queries.cursor import decode_cursor, encode_cursor
from app.queries.deps import ReadDB, User, get_node_scope
from app.queries.params import check_range, require_aware, utc_iso

from .schemas import Condition, ConditionOp, QueryPage, QueryRequest, QueryRow

router = APIRouter()

GENERATOR = "iot-platform backend app.analysis explorer v1"
_TIME_COL = {"server": "o.server_received_at", "device": "o.device_utc"}
_OPS = {
    ConditionOp.lt: "<",
    ConditionOp.lte: "<=",
    ConditionOp.gt: ">",
    ConditionOp.gte: ">=",
    ConditionOp.eq: "=",
    ConditionOp.ne: "<>",
}

_SELECT = """
    o.observation_id, o.node_id, o.boot_counter, o.sample_sequence, o.server_received_at,
    o.device_utc, o.time_quality, o.delivery_type, o.first_raw_message_id,
    o.observation_sha256,
    (SELECT rf.classification FROM raw_messages rf
      WHERE rf.raw_message_id = o.first_raw_message_id) AS classification,
    (SELECT count(*) FROM raw_messages rc WHERE rc.observation_id = o.observation_id)
        AS receptions,
    (SELECT count(*) FROM raw_messages rx WHERE rx.observation_id = o.observation_id
        AND rx.classification = 'IDENTITY_CONFLICT') AS conflicts
"""


def numeric_expr(param: str) -> str:
    """Valor numérico de una ruta de ``data`` (NULL si falta, es null o no es número)."""
    return (
        f"CASE WHEN jsonb_typeof(o.data #> CAST(:{param} AS text[])) = 'number' "
        f"THEN (o.data #>> CAST(:{param} AS text[]))::double precision END"
    )


def canonical(req: QueryRequest) -> dict[str, Any]:
    """Forma canónica de la consulta: mismo significado = mismo texto = mismo SHA-256."""
    body = req.model_dump(mode="json", by_alias=True)
    body["node_ids"] = sorted(set(req.node_ids))
    body["classifications"] = sorted(set(req.classifications))
    body["time_quality"] = sorted(set(req.time_quality))
    for k in ("from", "to"):
        v = getattr(req, "from_" if k == "from" else k)
        body[k] = utc_iso(v.astimezone(UTC)) if v is not None else None
    return body


def query_sha256(body: dict[str, Any]) -> str:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _condition_sql(i: int, c: Condition, params: dict[str, Any]) -> str:
    p = f"cp{i}"
    params[p] = c.field.split(".")
    expr = numeric_expr(p)
    n = c.needs_values()
    if n >= 1 and c.value is None:
        raise HTTPException(422, detail=f"La condición sobre '{c.field}' necesita 'value'")
    if n == 2 and c.value2 is None:
        raise HTTPException(422, detail=f"'between' sobre '{c.field}' necesita 'value2'")
    if c.op is ConditionOp.is_null:
        return f"({expr}) IS NULL"
    if c.op is ConditionOp.is_number:
        return f"({expr}) IS NOT NULL"
    if c.op is ConditionOp.between:
        lo, hi = sorted((float(c.value or 0), float(c.value2 or 0)))
        params[f"cv{i}"], params[f"cw{i}"] = lo, hi
        return f"({expr}) BETWEEN :cv{i} AND :cw{i}"
    params[f"cv{i}"] = c.value
    return f"({expr}) {_OPS[c.op]} :cv{i}"


async def authorize_nodes(db: ReadDB, user: Any, node_ids: list[str]) -> list[str]:
    seen: list[str] = []
    for node_id in dict.fromkeys(node_ids):
        scope = await get_node_scope(node_id, user, db)
        seen.append(scope.node_id)
    return seen


def build_where(req: QueryRequest, node_ids: list[str]) -> tuple[list[str], dict[str, Any]]:
    tcol = _TIME_COL[req.time_basis]
    start, end = require_aware("from", req.from_), require_aware("to", req.to)
    check_range(start, end)
    if (req.from_sequence is not None or req.to_sequence is not None) and (
        req.boot_counter is None
    ):
        raise HTTPException(422, detail="from_sequence/to_sequence exigen boot_counter")
    params: dict[str, Any] = {"node_ids": node_ids}
    where = ["o.node_id = ANY(:node_ids)"]
    if req.time_basis == "device":
        where.append("o.device_utc IS NOT NULL")
    if start is not None:
        where.append(f"{tcol} >= :start")
        params["start"] = start
    if end is not None:
        where.append(f"{tcol} < :end")
        params["end"] = end
    if req.boot_counter is not None:
        where.append("o.boot_counter = :boot")
        params["boot"] = req.boot_counter
    if req.from_sequence is not None:
        where.append("o.sample_sequence >= :fs")
        params["fs"] = req.from_sequence
    if req.to_sequence is not None:
        where.append("o.sample_sequence <= :ts")
        params["ts"] = req.to_sequence
    if req.time_quality:
        where.append("o.time_quality = ANY(:tq)")
        params["tq"] = list(req.time_quality)
    if req.delivery_type is not None:
        where.append("o.delivery_type = :dt")
        params["dt"] = req.delivery_type
    if req.classifications:
        where.append(
            "EXISTS (SELECT 1 FROM raw_messages rf WHERE rf.raw_message_id = "
            "o.first_raw_message_id AND rf.classification = ANY(:cls))"
        )
        params["cls"] = list(req.classifications)
    for flag, cls in (
        (req.with_duplicates, "DUPLICATED"),
        (req.with_conflicts, "IDENTITY_CONFLICT"),
    ):
        if flag is None:
            continue
        sub = (
            "EXISTS (SELECT 1 FROM raw_messages rd WHERE rd.observation_id = o.observation_id "
            f"AND rd.classification = '{cls}')"
        )
        where.append(sub if flag else f"NOT {sub}")
    for i, c in enumerate(req.conditions):
        where.append(_condition_sql(i, c, params))
    return where, params


def _values_select(req: QueryRequest, params: dict[str, Any]) -> str:
    cols = []
    for i, f in enumerate(req.fields):
        params[f"fp{i}"] = f.split(".")
        cols.append(f"o.data #> CAST(:fp{i} AS text[]) AS f{i}")
    return (", " + ", ".join(cols)) if cols else ""


def _row(req: QueryRequest, r: Any) -> QueryRow:
    m = r._mapping
    return QueryRow(
        observation_id=r.observation_id,
        node_id=r.node_id,
        boot_counter=r.boot_counter,
        sample_sequence=r.sample_sequence,
        server_received_at=utc_iso(r.server_received_at) or "",
        device_utc=utc_iso(r.device_utc),
        time_quality=r.time_quality,
        delivery_type=r.delivery_type,
        classification=r.classification,
        receptions=r.receptions,
        conflicts=r.conflicts,
        first_raw_message_id=r.first_raw_message_id,
        observation_sha256=hexb(r.observation_sha256) or "",
        values={f: m[f"f{i}"] for i, f in enumerate(req.fields)},
    )


@router.post("/query/observations", response_model=QueryPage)
async def query_observations(
    req: QueryRequest,
    user: User,
    db: ReadDB,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    cursor: str | None = None,
    with_total: Annotated[bool, Query(description="Contar las filas que cumplen")] = False,
) -> QueryPage:
    """Observaciones canónicas de varios nodos que cumplen todos los filtros.

    Es un POST porque la consulta es estructurada (condiciones por campo), pero no
    escribe nada: corre en una transacción de solo lectura. Orden por el reloj elegido y
    ``observation_id``; paginación por cursor atado a la consulta.
    """
    nodes = await authorize_nodes(db, user, req.node_ids)
    body = canonical(req)
    where, params = build_where(req, nodes)
    tcol = _TIME_COL[req.time_basis]
    direction = "ASC" if req.order == "asc" else "DESC"
    if cursor:
        k1, k2 = decode_cursor(cursor, body, 2)
        op = ">" if req.order == "asc" else "<"
        where.append(f"({tcol}, o.observation_id) {op} (:k1, :k2)")
        params["k1"], params["k2"] = k1, k2
    where_sql = " AND ".join(where)
    values = _values_select(req, params)
    rows = (
        await db.execute(
            text(
                f"SELECT {_SELECT}{values}, {tcol} AS k1 FROM observations o WHERE {where_sql} "
                f"ORDER BY {tcol} {direction}, o.observation_id {direction} LIMIT :limit"
            ),
            {**params, "limit": limit + 1},
        )
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        encode_cursor((rows[-1].k1, rows[-1].observation_id), body) if more and rows else None
    )
    total = None
    if with_total:
        count_where = " AND ".join(w for w in where if not w.startswith(f"({tcol}, o."))
        count_params = {k: v for k, v in params.items() if k not in ("k1", "k2")}
        total = (
            await db.execute(
                text(f"SELECT count(*) FROM observations o WHERE {count_where}"), count_params
            )
        ).scalar_one()
    return QueryPage(
        items=[_row(req, r) for r in rows],
        next_cursor=next_cursor,
        total=total,
        query_sha256=query_sha256(body),
        query=body,
        limit=limit,
    )


class QueryExportFormat(StrEnum):
    csv = "csv"
    ndjson = "ndjson"


_EXPORT_COLUMNS = [
    "observation_id",
    "node_id",
    "boot_counter",
    "sample_sequence",
    "classification",
    "receptions",
    "conflicts",
    "time_quality",
    "delivery_type",
    "device_utc",
    "server_received_at",
    "first_raw_message_id",
    "observation_sha256",
]


def _export_record(req: QueryRequest, r: QueryRow) -> dict[str, Any]:
    rec = r.model_dump(exclude={"values"})
    for f in req.fields:
        rec[f"data.{f}"] = r.values.get(f)
    return rec


def _csv_cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, separators=(",", ":"), ensure_ascii=False)
    if isinstance(v, bool):
        return "true" if v else "false"
    return v


@router.post(
    "/query/export",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}, "application/x-ndjson": {}}}},
)
async def export_query(
    req: QueryRequest,
    user: User,
    db: ReadDB,
    format: QueryExportFormat = QueryExportFormat.csv,
    max_rows: Annotated[int, Query(ge=1, le=1_000_000)] = 200_000,
    embed_metadata: bool = True,
) -> StreamingResponse:
    """Exporta todas las filas de la consulta (sin paginar) con su procedencia.

    Cabeceras ``X-Export-Id``, ``X-Export-Sha256`` (del cuerpo completo),
    ``X-Export-Query-Sha256``, ``X-Export-Generated-At`` y ``X-Export-Rows``. En CSV,
    con ``embed_metadata`` (por defecto) el archivo empieza con líneas ``# clave: valor``
    y termina con ``# fin: filas=N``.
    """
    nodes = await authorize_nodes(db, user, req.node_ids)
    body = canonical(req)
    qsha = query_sha256(body)
    where, params = build_where(req, nodes)
    where_sql = " AND ".join(where)
    total = (
        await db.execute(text(f"SELECT count(*) FROM observations o WHERE {where_sql}"), params)
    ).scalar_one()
    if total > max_rows:
        raise HTTPException(
            413,
            detail=f"La consulta devuelve {total} filas y el máximo es {max_rows}. "
            "Acota el rango o sube max_rows; no se entregan archivos parciales.",
        )
    tcol = _TIME_COL[req.time_basis]
    direction = "ASC" if req.order == "asc" else "DESC"
    values = _values_select(req, params)
    result = await db.stream(
        text(
            f"SELECT {_SELECT}{values} FROM observations o WHERE {where_sql} "
            f"ORDER BY {tcol} {direction}, o.observation_id {direction}"
        ),
        params,
    )
    export_id = str(uuid.uuid4())
    generated_at = utc_iso(datetime.now(UTC)) or ""
    meta = {
        "export_id": export_id,
        "generator": GENERATOR,
        "generated_at": generated_at,
        "query_sha256": qsha,
        "query": json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        "rows": str(total),
    }
    columns = _EXPORT_COLUMNS + [f"data.{f}" for f in req.fields]
    spool = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)  # noqa: SIM115
    digest = hashlib.sha256()

    def write(chunk: str) -> None:
        b = chunk.encode()
        digest.update(b)
        spool.write(b)

    if format is QueryExportFormat.csv:
        if embed_metadata:
            for k, v in meta.items():
                write(f"# {k}: {v}\n")
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(columns)
        write(buf.getvalue())
    elif embed_metadata:
        write(json.dumps({"record_type": "export_metadata", **meta}, ensure_ascii=False) + "\n")

    n = 0
    async for r in result:
        rec = _export_record(req, _row(req, r))
        n += 1
        if format is QueryExportFormat.csv:
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerow([_csv_cell(rec[c]) for c in columns])
            write(buf.getvalue())
        else:
            write(json.dumps({"record_type": "observation", **rec}, ensure_ascii=False) + "\n")
    if format is QueryExportFormat.csv and embed_metadata:
        write(f"# fin: filas={n}\n")
    if n != total:  # la instantánea REPEATABLE READ lo impide; si pasara, no se entrega
        spool.close()
        raise HTTPException(500, detail="El recuento y las filas no coinciden")
    spool.seek(0)

    def chunks() -> Iterator[bytes]:
        try:
            while block := spool.read(64 * 1024):
                yield block
        finally:
            spool.close()

    ext = "csv" if format is QueryExportFormat.csv else "ndjson"
    media = "text/csv; charset=utf-8" if ext == "csv" else "application/x-ndjson"
    return StreamingResponse(
        chunks(),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="consulta-{export_id[:8]}.{ext}"',
            "X-Export-Id": export_id,
            "X-Export-Sha256": digest.hexdigest(),
            "X-Export-Query-Sha256": qsha,
            "X-Export-Generated-At": generated_at,
            "X-Export-Rows": str(n),
            "Access-Control-Expose-Headers": "X-Export-Id, X-Export-Sha256, "
            "X-Export-Query-Sha256, X-Export-Generated-At, X-Export-Rows, Content-Disposition",
        },
    )
