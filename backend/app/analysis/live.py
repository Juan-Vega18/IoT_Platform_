"""Flujo en vivo de un nodo por Server-Sent Events, leyendo SOLO de la base de datos.

La API no se suscribe a MQTT (AGENTS.md §7.6): consulta la BD una vez por segundo y
emite lo que el worker ya confirmó. Así, lo que se ve en vivo es exactamente la
evidencia guardada, con su identidad.

Eventos (``text/event-stream``):

- ``observation``: una observación canónica nueva, con identidad, los dos relojes,
  calidad temporal, tipo de entrega, clasificación de su recepción y los valores de los
  campos pedidos. Si su clasificación es ``GAP``, ``prev_sequence`` dice cuál era la
  secuencia anterior más alta recibida antes que ella en ese arranque (el hueco que se
  detectó al llegar es lo que hay en medio; puede rellenarse después).
- ``reception``: una recepción repetida (``DUPLICATED``), en conflicto
  (``IDENTITY_CONFLICT``) o rechazada del nodo.
- ``end``: el servidor cierra el flujo (tiempo máximo o acceso retirado). El cliente
  reconecta con ``since`` = último ``server_received_at`` visto.

Orden y completitud: las transacciones del worker pueden confirmar con un
``server_received_at`` algo anterior al último emitido. Por eso cada consulta mira
``OVERLAP_S`` segundos hacia atrás y descarta lo ya emitido por su id: ninguna fila
confirmada dentro de ese margen se pierde ni se emite dos veces.
"""

# S608: SQL de fragmentos fijos; los valores del usuario van como parámetros.
# ruff: noqa: S608

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.queries.convert import hexb
from app.queries.deps import _NODE_ACCESS_SQL, Node, User, _user_params
from app.queries.params import require_aware, utc_iso

from .explorer import numeric_expr
from .schemas import check_field_path

router = APIRouter()

POLL_S = 1.0
OVERLAP_S = 10.0
HEARTBEAT_S = 15.0
BATCH = 500
MAX_FIELDS = 8

_OBS_SQL = """
    SELECT o.observation_id, o.boot_counter, o.sample_sequence, o.server_received_at,
           o.device_utc, o.time_quality, o.delivery_type, o.first_raw_message_id,
           o.observation_sha256,
           (SELECT rf.classification FROM raw_messages rf
             WHERE rf.raw_message_id = o.first_raw_message_id) AS classification
           {values}
    FROM observations o
    WHERE o.node_id = :node_id AND o.server_received_at >= :low
      AND NOT (o.observation_id = ANY(:sent))
    ORDER BY o.server_received_at, o.observation_id
    LIMIT :batch
"""

_PREV_SQL = """
    SELECT max(sample_sequence) FROM observations
    WHERE node_id = :node_id AND boot_counter = :boot AND sample_sequence < :seq
      AND first_raw_message_id < :raw
"""

_RAW_SQL = """
    SELECT r.raw_message_id, r.server_received_at, r.validation_status, r.rejection_code,
           r.classification, r.boot_counter, r.sample_sequence, r.observation_id,
           r.payload_sha256
    FROM raw_messages r
    WHERE r.node_id = :node_id AND r.server_received_at >= :low
      AND (r.validation_status = 'REJECTED'
           OR r.classification IN ('DUPLICATED', 'IDENTITY_CONFLICT'))
      AND NOT (r.raw_message_id = ANY(:sent))
    ORDER BY r.server_received_at, r.raw_message_id
    LIMIT :batch
"""


def sse(event: str, data: dict[str, Any], event_id: str | None = None) -> bytes:
    lines = [f"event: {event}"]
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append("data: " + json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return ("\n".join(lines) + "\n\n").encode()


def _ms(t: datetime | None) -> int | None:
    return None if t is None else int(t.timestamp() * 1000)


class _Window:
    """Ids ya emitidos dentro del margen de solape, con su instante."""

    def __init__(self, low: datetime) -> None:
        self.low = low
        self.seen: dict[int, datetime] = {}

    def add(self, key: int, t: datetime) -> None:
        self.seen[key] = t
        if t - timedelta(seconds=OVERLAP_S) > self.low:
            self.low = t - timedelta(seconds=OVERLAP_S)
        self.seen = {k: v for k, v in self.seen.items() if v >= self.low}

    def ids(self) -> list[int]:
        return list(self.seen)


async def _read_tx(session: AsyncSession) -> None:
    await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    await session.execute(text("SET LOCAL statement_timeout = 10000"))
    await session.execute(text("SET LOCAL jit = off"))


async def _poll(
    maker: async_sessionmaker[AsyncSession],
    user: Any,
    node_id: str,
    fields: list[str],
    obs_w: _Window,
    raw_w: _Window,
) -> tuple[bool, list[bytes]]:
    out: list[bytes] = []
    async with maker() as s:
        await _read_tx(s)
        access = (
            await s.execute(_NODE_ACCESS_SQL, {"node_id": node_id, **_user_params(user)})
        ).first()
        if access is None:
            return False, out
        params: dict[str, Any] = {"node_id": node_id, "batch": BATCH}
        values = ""
        for i, f in enumerate(fields):
            params[f"p{i}"] = f.split(".")
            values += f", {numeric_expr(f'p{i}')} AS v{i}"
        rows = (
            await s.execute(
                text(_OBS_SQL.format(values=values)),
                {**params, "low": obs_w.low, "sent": obs_w.ids()},
            )
        ).all()
        for r in rows:
            prev = None
            if r.classification == "GAP":
                prev = (
                    await s.execute(
                        text(_PREV_SQL),
                        {
                            "node_id": node_id,
                            "boot": r.boot_counter,
                            "seq": r.sample_sequence,
                            "raw": r.first_raw_message_id,
                        },
                    )
                ).scalar_one_or_none()
            m = r._mapping
            out.append(
                sse(
                    "observation",
                    {
                        "observation_id": r.observation_id,
                        "node_id": node_id,
                        "boot_counter": r.boot_counter,
                        "sample_sequence": r.sample_sequence,
                        "server_received_at": utc_iso(r.server_received_at),
                        "t_server_ms": _ms(r.server_received_at),
                        "device_utc": utc_iso(r.device_utc),
                        "t_device_ms": _ms(r.device_utc),
                        "time_quality": r.time_quality,
                        "delivery_type": r.delivery_type,
                        "classification": r.classification,
                        "prev_sequence": prev,
                        "first_raw_message_id": r.first_raw_message_id,
                        "observation_sha256": hexb(r.observation_sha256),
                        "values": {f: m[f"v{i}"] for i, f in enumerate(fields)},
                    },
                    str(r.observation_id),
                )
            )
            obs_w.add(r.observation_id, r.server_received_at)
        raws = (
            await s.execute(text(_RAW_SQL), {**params, "low": raw_w.low, "sent": raw_w.ids()})
        ).all()
        for r in raws:
            out.append(
                sse(
                    "reception",
                    {
                        "raw_message_id": r.raw_message_id,
                        "node_id": node_id,
                        "server_received_at": utc_iso(r.server_received_at),
                        "t_server_ms": _ms(r.server_received_at),
                        "validation_status": r.validation_status,
                        "rejection_code": r.rejection_code,
                        "classification": r.classification,
                        "boot_counter": r.boot_counter,
                        "sample_sequence": r.sample_sequence,
                        "observation_id": r.observation_id,
                        "payload_sha256": hexb(r.payload_sha256),
                    },
                )
            )
            raw_w.add(r.raw_message_id, r.server_received_at)
        await s.rollback()
    return True, out


@router.get(
    "/nodes/{node_id}/live",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def live(
    request: Request,
    node: Node,
    user: User,
    fields: Annotated[
        list[str], Query(description="Campos numéricos de data que se emiten con cada observación")
    ] = [],  # noqa: B006 - FastAPI copia el valor por defecto
    since: Annotated[
        datetime | None,
        Query(description="Emitir desde este server_received_at (por defecto, hace 60 s)"),
    ] = None,
    max_seconds: Annotated[int, Query(ge=1, le=1800)] = 900,
) -> StreamingResponse:
    """Observaciones y recepciones nuevas del nodo, en cuanto el worker las confirma."""
    if len(fields) > MAX_FIELDS:
        raise HTTPException(422, detail=f"Como máximo {MAX_FIELDS} campos")
    try:
        fields = [check_field_path(f) for f in fields]
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from None
    start = require_aware("since", since) or (datetime.now(UTC) - timedelta(seconds=60))
    maker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    node_id = node.node_id

    async def stream() -> AsyncIterator[bytes]:
        obs_w, raw_w = _Window(start), _Window(start)
        t0 = time.monotonic()
        last_beat = t0
        yield sse(
            "hello",
            {
                "node_id": node_id,
                "since": utc_iso(start),
                "fields": fields,
                "poll_seconds": POLL_S,
                "overlap_seconds": OVERLAP_S,
            },
        )
        reason = "max_seconds"
        while time.monotonic() - t0 < max_seconds:
            if await request.is_disconnected():
                return
            ok, events = await _poll(maker, user, node_id, fields, obs_w, raw_w)
            if not ok:
                reason = "sin_acceso"
                break
            for e in events:
                yield e
            now = time.monotonic()
            if now - last_beat >= HEARTBEAT_S:
                last_beat = now
                yield b": latido\n\n"
            await asyncio.sleep(POLL_S)
        yield sse("end", {"reason": reason, "resume_since": utc_iso(obs_w.low)})

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
