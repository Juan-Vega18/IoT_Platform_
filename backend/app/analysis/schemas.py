"""Modelos del análisis libre (explorador, Y frente a X, marcas y flujo en vivo)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.queries.fields import _FIELD_RE

MAX_QUERY_NODES = 20
MAX_QUERY_FIELDS = 16
MAX_CONDITIONS = 8


def check_field_path(value: str) -> str:
    if not _FIELD_RE.match(value):
        raise ValueError(
            "ruta con puntos dentro de data (p. ej. temperature_c o env.temperature_c)"
        )
    return value


class ConditionOp(StrEnum):
    lt = "lt"
    lte = "lte"
    gt = "gt"
    gte = "gte"
    eq = "eq"
    ne = "ne"
    between = "between"
    is_null = "is_null"
    is_number = "is_number"


class Condition(BaseModel):
    """Condición sobre el valor numérico de un campo de ``data``.

    ``is_null`` es verdadera si el campo falta, es null o no es un número;
    ``is_number`` es la contraria. ``between`` incluye los dos extremos.
    """

    model_config = ConfigDict(extra="forbid")

    field: str
    op: ConditionOp
    value: float | None = None
    value2: float | None = None

    @field_validator("field")
    @classmethod
    def _check(cls, v: str) -> str:
        return check_field_path(v)

    def needs_values(self) -> int:
        if self.op in (ConditionOp.is_null, ConditionOp.is_number):
            return 0
        return 2 if self.op is ConditionOp.between else 1


class QueryRequest(BaseModel):
    """Consulta del explorador. Todos los filtros se combinan con AND."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    node_ids: list[str] = Field(min_length=1, max_length=MAX_QUERY_NODES)
    time_basis: Literal["server", "device"] = "server"
    from_: datetime | None = Field(default=None, alias="from")
    to: datetime | None = None
    boot_counter: int | None = Field(default=None, ge=0)
    from_sequence: int | None = Field(default=None, ge=0)
    to_sequence: int | None = Field(default=None, ge=0)
    classifications: list[Literal["NEW", "GAP", "OUT_OF_ORDER"]] = Field(
        default_factory=list,
        description="Clasificación de la recepción canónica (la que creó la observación)",
    )
    time_quality: list[Literal["SYNCED", "UNSYNCED", "NO_DEVICE_TIME"]] = Field(
        default_factory=list
    )
    delivery_type: Literal["LIVE", "BACKLOG"] | None = None
    with_duplicates: bool | None = Field(
        default=None, description="true: solo identidades que llegaron más de una vez"
    )
    with_conflicts: bool | None = Field(
        default=None, description="true: solo identidades con una recepción IDENTITY_CONFLICT"
    )
    conditions: list[Condition] = Field(default_factory=list, max_length=MAX_CONDITIONS)
    fields: list[str] = Field(default_factory=list, max_length=MAX_QUERY_FIELDS)
    order: Literal["asc", "desc"] = "desc"

    @field_validator("fields")
    @classmethod
    def _check_fields(cls, v: list[str]) -> list[str]:
        return [check_field_path(x) for x in v]


class QueryRow(BaseModel):
    observation_id: int
    node_id: str
    boot_counter: int
    sample_sequence: int
    server_received_at: str
    device_utc: str | None
    time_quality: str
    delivery_type: str
    classification: str | None = Field(description="Clasificación de la recepción canónica")
    receptions: int = Field(description="Veces que llegó la identidad (1 = sin duplicados)")
    conflicts: int = Field(description="Recepciones IDENTITY_CONFLICT de la identidad")
    first_raw_message_id: int
    observation_sha256: str
    values: dict[str, Any] = Field(
        description="Valor JSON de cada campo pedido tal como está en data (null si falta)"
    )


class QueryPage(BaseModel):
    items: list[QueryRow]
    next_cursor: str | None
    total: int | None = Field(description="Filas que cumplen la consulta (si se pidió)")
    query_sha256: str = Field(description="SHA-256 de la consulta canónica (reproducibilidad)")
    query: dict[str, Any] = Field(description="Consulta canónica que se ejecutó")
    limit: int


class XYField(BaseModel):
    path: str
    unit: str | None


class XYSeries(BaseModel):
    node_id: str
    x: XYField
    y: XYField
    time_basis: str
    total_pairs: int = Field(description="Observaciones con X e Y numéricos en el rango")
    incomplete: int = Field(description="Observaciones del rango sin X o sin Y numérico")
    reduced: bool = Field(description="True si se aplicó la reducción por rejilla")
    reduction: str | None = Field(
        description="'grid': una observación real por celda de la rejilla, sin interpolar"
    )
    grid: int | None = Field(description="Celdas por eje de la rejilla, si se redujo")
    points: list[tuple[float, float, int, int, int, int, int]] = Field(
        description="[x, y, boot_counter, sample_sequence, observation_id, t_ms, "
        "observaciones_en_la_celda]"
    )


class MarkKind(StrEnum):
    DUPLICATED = "DUPLICATED"
    IDENTITY_CONFLICT = "IDENTITY_CONFLICT"
    OUT_OF_ORDER = "OUT_OF_ORDER"


class Mark(BaseModel):
    t_ms: int
    boot_counter: int
    sample_sequence: int
    observation_id: int
    kind: MarkKind
    count: int = Field(description="Recepciones de ese tipo para la identidad")


class MarkList(BaseModel):
    node_id: str
    time_basis: str
    items: list[Mark]
    truncated: bool
