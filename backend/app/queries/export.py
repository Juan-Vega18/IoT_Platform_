"""Exportación reproducible de observaciones (CSV, NDJSON, Parquet).

Cada archivo lleva su procedencia:

- Cabeceras: ``X-Export-Id``, ``X-Export-Sha256`` (SHA-256 del cuerpo completo),
  ``X-Export-Query`` (parámetros canónicos), ``X-Export-Generated-At``, ``X-Export-Rows``.
- Dentro del archivo: CSV con líneas ``# clave: valor`` al inicio y ``# fin`` al final
  (``embed_metadata``); Parquet con los mismos metadatos en el pie (clave ``iot.export``);
  NDJSON, opcionalmente, con una primera línea ``record_type = export_metadata``.
- Por fila: identidad, los tres tiempos, ``observation_sha256`` y ``payload_sha256`` de
  la recepción, para enlazar cada valor con los bytes crudos.

La exportación nunca se trunca en silencio: si el rango supera ``max_rows``, responde
413 y no entrega un archivo parcial. Se escribe primero en un temporal (memoria y,
pasado un umbral, disco) para poder calcular el SHA-256 antes de enviar.
"""

# S608: el SQL se compone solo con fragmentos fijos de este paquete (columnas y
# condiciones elegidas de tablas cerradas); todo valor del usuario va como parámetro.
# ruff: noqa: S608

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import text

from .convert import hexb
from .deps import Node, ReadDB
from .fields import parse_field
from .params import SortOrder, TimeAxis, check_range, require_aware, utc_iso
from .series import AXIS_KEYS, SeriesFilter

router = APIRouter()

GENERATOR = "iot-platform backend app.queries export v1"
BATCH = 5_000
SPOOL_BYTES = 32 * 1024 * 1024


class ExportFormat(StrEnum):
    csv = "csv"
    ndjson = "ndjson"
    parquet = "parquet"


BASE_COLUMNS: list[tuple[str, pa.DataType]] = [
    ("record_type", pa.string()),
    ("observation_id", pa.int64()),
    ("raw_message_id", pa.int64()),
    ("node_id", pa.string()),
    ("boot_counter", pa.int64()),
    ("sample_sequence", pa.int64()),
    ("classification", pa.string()),
    ("device_type_id", pa.string()),
    ("device_type_version", pa.int32()),
    ("schema_version", pa.string()),
    ("delivery_type", pa.string()),
    ("time_source", pa.string()),
    ("time_quality", pa.string()),
    ("device_utc", pa.timestamp("us", tz="UTC")),
    ("device_utc_raw", pa.string()),
    ("device_uptime_ms", pa.int64()),
    ("time_uncertainty_ms", pa.float64()),
    ("server_received_at", pa.timestamp("us", tz="UTC")),
    ("persisted_at", pa.timestamp("us", tz="UTC")),
    ("server_minus_device_ms", pa.float64()),
    ("observation_sha256", pa.string()),
    ("payload_sha256", pa.string()),
    ("payload_size", pa.int32()),
    ("receiver_id", pa.string()),
    ("broker_id", pa.string()),
    ("mqtt_dup", pa.bool_()),
]

_HEX_COLUMNS = {"observation_sha256", "payload_sha256"}

_SELECT_OBS = """
    'observation' AS record_type, o.observation_id, r.raw_message_id, o.node_id,
    o.boot_counter, o.sample_sequence, r.classification, o.device_type_id,
    o.device_type_version, o.schema_version, o.delivery_type, o.time_source, o.time_quality,
    o.device_utc, o.device_utc_raw, o.device_uptime_ms, o.time_uncertainty_ms,
    o.server_received_at, o.persisted_at,
    (EXTRACT(EPOCH FROM (o.server_received_at - o.device_utc)) * 1000)::double precision
        AS server_minus_device_ms,
    o.observation_sha256, r.payload_sha256, r.payload_size, r.receiver_id, r.broker_id,
    r.mqtt_dup, o.data, {payload} AS payload, 0 AS record_order, {k1} AS k1, {k2} AS k2
"""

# Recepciones no canónicas de la misma identidad (DUPLICATED / IDENTITY_CONFLICT). Su
# contenido está en los bytes crudos; no se copian los campos de la observación canónica
# para no atribuirles un tiempo o unos datos que quizá no declararon (conflictos).
_SELECT_RECEPTION = """
    'reception' AS record_type, o.observation_id, r.raw_message_id, o.node_id,
    o.boot_counter, o.sample_sequence, r.classification, o.device_type_id,
    o.device_type_version, NULL::text, NULL::text, NULL::text, NULL::text,
    NULL::timestamptz, NULL::text, NULL::bigint, NULL::double precision,
    r.server_received_at, r.persisted_at, NULL::double precision,
    NULL::bytea, r.payload_sha256, r.payload_size, r.receiver_id, r.broker_id,
    r.mqtt_dup, NULL::jsonb, {payload}, 1, {k1}, {k2}
"""


def _canonical_query(params: dict[str, Any]) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)


def _cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return utc_iso(value)
    if isinstance(value, bytes | memoryview):
        return bytes(value).hex()
    return value


def _dig(data: Any, path: list[str]) -> Any:
    for seg in path:
        if isinstance(data, dict):
            data = data.get(seg)
        elif isinstance(data, list) and seg.isdigit() and int(seg) < len(data):
            data = data[int(seg)]
        else:
            return None
    if isinstance(data, bool) or not isinstance(data, int | float):
        return None
    return data


class _HashingFile:
    """Archivo temporal que calcula el SHA-256 de todo lo escrito."""

    def __init__(self) -> None:
        self.f = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)  # noqa: SIM115
        self.h = hashlib.sha256()
        self.size = 0
        self.closed = False

    def write(self, b: bytes) -> int:
        self.h.update(b)
        self.size += len(b)
        return self.f.write(b)

    def tell(self) -> int:
        return self.size

    def flush(self) -> None:
        self.f.flush()

    def close(self) -> None:  # pyarrow cierra el sink al terminar; lo ignoramos
        pass

    def chunks(self) -> Iterator[bytes]:
        self.f.seek(0)
        try:
            while chunk := self.f.read(1024 * 1024):
                yield chunk
        finally:
            self.f.close()


@router.get(
    "/nodes/{node_id}/export",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "text/csv": {},
                "application/x-ndjson": {},
                "application/vnd.apache.parquet": {},
            }
        },
        413: {"description": "El rango supera max_rows; no se entrega un archivo parcial"},
    },
)
async def export_observations(
    node: Node,
    db: ReadDB,
    format: ExportFormat,  # noqa: A002 - nombre del contrato
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query(alias="to")] = None,
    time_basis: TimeAxis = TimeAxis.server,
    boot_counter: Annotated[int | None, Query(ge=0)] = None,
    fields: Annotated[
        str | None, Query(description="Campos de data a columnas, separados por coma")
    ] = None,
    include_data: bool = True,
    include_raw: Annotated[bool, Query(description="Añade payload_base64 (bytes exactos)")] = False,
    include_duplicates: Annotated[
        bool, Query(description="Añade las recepciones DUPLICATED e IDENTITY_CONFLICT")
    ] = False,
    embed_metadata: Annotated[
        bool | None,
        Query(description="Metadatos dentro del archivo. Por defecto: CSV sí, NDJSON no"),
    ] = None,
    max_rows: Annotated[int, Query(ge=1, le=5_000_000)] = 1_000_000,
) -> StreamingResponse:
    """Exporta observaciones canónicas (orden ascendente del eje) con trazabilidad."""
    flt = SeriesFilter(
        node_id=node.node_id,
        axis=time_basis,
        order=SortOrder.asc,
        start=require_aware("from", from_),
        end=require_aware("to", to),
        boot_counter=boot_counter,
    )
    check_range(flt.start, flt.end)
    flt.validate()
    field_paths = [(f, parse_field(f)) for f in (fields.split(",") if fields else []) if f]
    embed = embed_metadata if embed_metadata is not None else format is ExportFormat.csv

    params: dict[str, Any] = {}
    where = " AND ".join(flt.where(params))
    k1, k2 = AXIS_KEYS[time_basis]
    payload = "r.payload" if include_raw else "NULL::bytea"
    sql = (
        f"SELECT {_SELECT_OBS.format(payload=payload, k1=k1, k2=k2)} "
        f"FROM observations o JOIN raw_messages r ON r.raw_message_id = o.first_raw_message_id "
        f"WHERE {where}"
    )
    if include_duplicates:
        sql += (
            f" UNION ALL SELECT {_SELECT_RECEPTION.format(payload=payload, k1=k1, k2=k2)} "
            "FROM observations o JOIN raw_messages r ON r.observation_id = o.observation_id "
            f"AND r.raw_message_id <> o.first_raw_message_id WHERE {where}"
        )
    # Recuento previo en la misma instantánea (REPEATABLE READ): permite rechazar con 413
    # antes de trabajar y escribir row_count dentro del archivo desde la cabecera.
    expected_rows: int = (
        await db.execute(text(f"SELECT count(*) FROM ({sql}) q"), params)
    ).scalar_one()
    if expected_rows > max_rows:
        raise HTTPException(
            413,
            detail=f"El rango tiene {expected_rows} filas (> max_rows={max_rows}); acota "
            "from/to o boot_counter. No se entrega un archivo parcial.",
        )
    sql += " ORDER BY k1, k2, record_order, raw_message_id"

    generated_at = datetime.now(UTC)
    export_id = str(uuid.uuid4())
    query_params = {
        "node_id": node.node_id,
        "format": format.value,
        "from": utc_iso(flt.start),
        "to": utc_iso(flt.end),
        "time_basis": time_basis.value,
        "boot_counter": boot_counter,
        "fields": [f for f, _ in field_paths],
        "include_data": include_data,
        "include_raw": include_raw,
        "include_duplicates": include_duplicates,
        "order": "asc",
    }
    snapshot: str = (await db.execute(text("SELECT pg_current_snapshot()::text"))).scalar_one()
    metadata: dict[str, Any] = {
        "export_id": export_id,
        "generated_at": utc_iso(generated_at),
        "generator": GENERATOR,
        "tenant_id": node.tenant_id,
        "node_id": node.node_id,
        "device_type": f"{node.device_type_id}@{node.device_type_version}",
        "query": query_params,
        "db_snapshot": snapshot,
        "row_count": expected_rows,
        "time_zone": "UTC; RFC 3339 con microsegundos",
        "contract": "ADR-003 v1 (identidad node_id, boot_counter, sample_sequence); ADR-004",
        "notes": "data_json es la copia de consulta (jsonb normalizado); la verdad son los "
        "bytes crudos, identificados por payload_sha256 y raw_message_id",
    }

    columns = list(BASE_COLUMNS)
    columns += [(f"data.{f}", pa.float64()) for f, _ in field_paths]
    if include_data:
        columns.append(("data_json", pa.string()))
    if include_raw:
        columns.append(("payload_base64", pa.string()))
    names = [c for c, _ in columns]

    def row_values(row: Any) -> list[Any]:
        values = [
            hexb(getattr(row, c)) if c in _HEX_COLUMNS else getattr(row, c) for c, _ in BASE_COLUMNS
        ]
        data = row.data
        values += [_dig(data, path) for _, path in field_paths]
        if include_data:
            values.append(
                json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                if data is not None
                else None
            )
        if include_raw:
            values.append(
                base64.b64encode(bytes(row.payload)).decode() if row.payload is not None else None
            )
        return values

    out = _HashingFile()
    count = 0
    schema = pa.schema(columns)
    writer: pq.ParquetWriter | None = None
    text_buf = io.StringIO()
    csv_writer = csv.writer(text_buf, lineterminator="\n")

    def flush_text() -> None:
        out.write(text_buf.getvalue().encode("utf-8"))
        text_buf.seek(0)
        text_buf.truncate()

    if format is ExportFormat.csv:
        if embed:
            for key, value in metadata.items():
                text_buf.write(f"# {key}: {json.dumps(value, ensure_ascii=False, default=str)}\n")
        csv_writer.writerow(names)
    elif format is ExportFormat.ndjson and embed:
        text_buf.write(json.dumps({"record_type": "export_metadata", **metadata}) + "\n")
    elif format is ExportFormat.parquet:
        writer = pq.ParquetWriter(
            out, schema.with_metadata({"iot.export": json.dumps(metadata)}), compression="zstd"
        )

    result = await db.stream(text(sql), params)
    async for batch in result.partitions(BATCH):
        count += len(batch)
        rows = [row_values(r) for r in batch]
        if format is ExportFormat.csv:
            csv_writer.writerows([[_cell(v) for v in r] for r in rows])
            flush_text()
        elif format is ExportFormat.ndjson:
            for r in rows:
                rec = {n: _cell(v) for n, v in zip(names, r, strict=True)}
                if include_data:
                    rec["data"] = json.loads(rec.pop("data_json")) if rec.get("data_json") else None
                text_buf.write(json.dumps(rec, ensure_ascii=False) + "\n")
            flush_text()
        else:
            assert writer is not None
            cols: list[Sequence[Any]] = (
                list(zip(*rows, strict=True)) if rows else [[] for _ in names]
            )
            writer.write_batch(
                pa.record_batch(
                    [pa.array(c, type=t) for c, (_, t) in zip(cols, columns, strict=True)],
                    schema=schema,
                )
            )

    if count != expected_rows:
        # Solo posible si la sesión no estaba en REPEATABLE READ (ver deps.get_read_db).
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Los datos cambiaron durante la exportación; vuelve a intentarlo.",
        )
    if format is ExportFormat.csv:
        if embed:
            text_buf.write(f"# fin: filas={count}\n")
        flush_text()
    elif format is ExportFormat.ndjson:
        flush_text()
    else:
        assert writer is not None
        writer.close()

    media = {
        ExportFormat.csv: "text/csv; charset=utf-8",
        ExportFormat.ndjson: "application/x-ndjson",
        ExportFormat.parquet: "application/vnd.apache.parquet",
    }[format]
    stamp = generated_at.strftime("%Y%m%dT%H%M%SZ")
    filename = f"{node.node_id}_{stamp}_{export_id[:8]}.{format.value}"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Length": str(out.size),
        "X-Export-Id": export_id,
        "X-Export-Sha256": out.h.hexdigest(),
        "X-Export-Query": _canonical_query(query_params),
        "X-Export-Generated-At": utc_iso(generated_at) or "",
        "X-Export-Rows": str(count),
        "Cache-Control": "private, no-store",
    }
    return StreamingResponse(out.chunks(), media_type=media, headers=headers)
