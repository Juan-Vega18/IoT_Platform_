"""Construcción de las consultas de series de observaciones (lista y exportación).

Todas las consultas filtran por ``node_id`` ya autorizado (``NodeScope``) y usan
parámetros enlazados; los nombres de columna salen de tablas cerradas, nunca del
usuario.
"""

# S608: el SQL se compone solo con fragmentos fijos de este paquete (columnas y
# condiciones elegidas de tablas cerradas); todo valor del usuario va como parámetro.
# ruff: noqa: S608

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from .params import DeliveryType, SortOrder, TimeAxis, TimeQuality

# Clave de orden (keyset) por eje. La segunda columna desempata y hace el orden total.
AXIS_KEYS: dict[TimeAxis, tuple[str, str]] = {
    TimeAxis.device: ("o.device_utc", "o.observation_id"),
    TimeAxis.server: ("o.server_received_at", "o.observation_id"),
    TimeAxis.sequence: ("o.boot_counter", "o.sample_sequence"),
}

OBSERVATION_COLUMNS = """
    o.observation_id, o.node_id, o.boot_counter, o.sample_sequence,
    o.device_type_id, o.device_type_version, o.schema_version, o.delivery_type,
    o.time_source, o.time_quality, o.device_utc_raw, o.device_utc, o.device_uptime_ms,
    o.time_uncertainty_ms, o.server_received_at, o.persisted_at,
    (EXTRACT(EPOCH FROM (o.server_received_at - o.device_utc)) * 1000)::double precision
        AS server_minus_device_ms,
    o.observation_sha256, o.first_raw_message_id
"""

# Recepciones de la identidad y clasificación de la canónica (usan índices de 0003).
RECEPTION_COLUMNS = """
    (SELECT count(*) FROM raw_messages rc WHERE rc.observation_id = o.observation_id)
        AS receptions,
    (SELECT rf.classification FROM raw_messages rf
      WHERE rf.raw_message_id = o.first_raw_message_id) AS classification
"""


@dataclass(slots=True)
class SeriesFilter:
    node_id: str
    axis: TimeAxis = TimeAxis.server
    order: SortOrder = SortOrder.desc
    start: datetime | None = None
    end: datetime | None = None
    boot_counter: int | None = None
    from_sequence: int | None = None
    to_sequence: int | None = None
    time_quality: list[TimeQuality] = field(default_factory=list)
    delivery_type: DeliveryType | None = None

    def validate(self) -> None:
        if self.axis is TimeAxis.sequence and (self.start or self.end):
            raise HTTPException(
                422,
                detail="Con time_basis=sequence se filtra por boot_counter, from_sequence "
                "y to_sequence, no por 'from'/'to'",
            )
        if (self.from_sequence is not None or self.to_sequence is not None) and (
            self.boot_counter is None
        ):
            raise HTTPException(
                422,
                detail="from_sequence/to_sequence exigen boot_counter",
            )

    def fingerprint(self) -> dict[str, Any]:
        """Filtros que definen la consulta (para atar el cursor a ella)."""
        return {
            "node": self.node_id,
            "axis": self.axis.value,
            "order": self.order.value,
            "from": self.start,
            "to": self.end,
            "boot": self.boot_counter,
            "fs": self.from_sequence,
            "ts": self.to_sequence,
            "tq": sorted(q.value for q in self.time_quality),
            "dt": self.delivery_type.value if self.delivery_type else None,
        }

    def where(self, params: dict[str, Any]) -> list[str]:
        clauses = ["o.node_id = :node_id"]
        params["node_id"] = self.node_id
        time_col = AXIS_KEYS[self.axis][0]
        if self.axis is TimeAxis.device:
            clauses.append("o.device_utc IS NOT NULL")
        if self.start is not None:
            clauses.append(f"{time_col} >= :start")
            params["start"] = self.start
        if self.end is not None:
            clauses.append(f"{time_col} < :end")
            params["end"] = self.end
        if self.boot_counter is not None:
            clauses.append("o.boot_counter = :boot_counter")
            params["boot_counter"] = self.boot_counter
        if self.from_sequence is not None:
            clauses.append("o.sample_sequence >= :from_sequence")
            params["from_sequence"] = self.from_sequence
        if self.to_sequence is not None:
            clauses.append("o.sample_sequence <= :to_sequence")
            params["to_sequence"] = self.to_sequence
        if self.time_quality:
            clauses.append("o.time_quality = ANY(:time_quality)")
            params["time_quality"] = [q.value for q in self.time_quality]
        if self.delivery_type is not None:
            clauses.append("o.delivery_type = :delivery_type")
            params["delivery_type"] = self.delivery_type.value
        return clauses


def keyset_sql(
    flt: SeriesFilter,
    *,
    after: tuple[Any, Any] | None,
    limit: int | None,
    select: str,
    joins: str = "",
) -> tuple[str, dict[str, Any]]:
    params: dict[str, Any] = {}
    clauses = flt.where(params)
    k1, k2 = AXIS_KEYS[flt.axis]
    direction = "ASC" if flt.order is SortOrder.asc else "DESC"
    if after is not None:
        op = ">" if flt.order is SortOrder.asc else "<"
        clauses.append(f"({k1}, {k2}) {op} (:after_1, :after_2)")
        params["after_1"], params["after_2"] = after
    sql = (
        f"SELECT {select} FROM observations o {joins} WHERE "
        + " AND ".join(clauses)
        + f" ORDER BY {k1} {direction}, {k2} {direction}"
    )
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = limit
    return sql, params


def row_key(axis: TimeAxis, row: Any) -> tuple[Any, Any]:
    if axis is TimeAxis.device:
        return (row.device_utc, row.observation_id)
    if axis is TimeAxis.server:
        return (row.server_received_at, row.observation_id)
    return (row.boot_counter, row.sample_sequence)
