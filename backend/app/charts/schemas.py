"""Especificación versionada de una gráfica guardada y modelos de tableros.

Una gráfica guardada describe **qué** se dibuja (nodos, campos, ejes, rango, agregación,
umbrales); nunca contiene valores medidos. Al abrirla, los datos se piden a la API de
consultas, con su identidad y sus controles de acceso.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.analysis.schemas import check_field_path

SPEC_VERSION = 1
_NODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")


class SeriesRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str
    field: str
    label: str | None = Field(default=None, max_length=60)
    axis: Literal["y", "y2"] = "y"

    @field_validator("node_id")
    @classmethod
    def _node(cls, v: str) -> str:
        if not _NODE_RE.match(v):
            raise ValueError("node_id no válido")
        return v

    @field_validator("field")
    @classmethod
    def _field(cls, v: str) -> str:
        return check_field_path(v)


class RelativeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["relative"] = "relative"
    last_seconds: int = Field(ge=60, le=366 * 86400)


class AbsoluteRange(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    mode: Literal["absolute"] = "absolute"
    from_: datetime = Field(alias="from")
    to: datetime

    @model_validator(mode="after")
    def _order(self) -> AbsoluteRange:
        if self.from_.tzinfo is None or self.to.tzinfo is None:
            raise ValueError("'from' y 'to' deben llevar zona horaria")
        if self.from_ >= self.to:
            raise ValueError("'from' debe ser anterior a 'to'")
        return self


class Aggregation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["none", "mean", "band"] = Field(
        default="none",
        description="none: observaciones (reducción min/max si son muchas); mean: media por "
        "ventana; band: media con banda mínimo-máximo por ventana",
    )
    window_seconds: float | None = Field(default=None, gt=0, le=366 * 86400)

    @model_validator(mode="after")
    def _window(self) -> Aggregation:
        if self.mode != "none" and self.window_seconds is None:
            raise ValueError("La agregación por ventana necesita window_seconds")
        return self


class Threshold(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: float
    label: str = Field(default="", max_length=40)
    kind: Literal["upper", "lower"] = "upper"


class ChartSpec(BaseModel):
    """Especificación v1. ``kind``: ``time`` (series en el tiempo), ``xy`` (Y frente a X de
    la misma observación) o ``live`` (en vivo, con estadísticas móviles)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["time", "xy", "live"] = "time"
    series: list[SeriesRef] = Field(min_length=1, max_length=8)
    x_field: str | None = Field(default=None, description="Campo del eje X (solo kind=xy)")
    time_basis: Literal["server", "device"] = "server"
    range: Annotated[RelativeRange | AbsoluteRange, Field(discriminator="mode")] = Field(
        default_factory=lambda: RelativeRange(last_seconds=86400)
    )
    aggregation: Aggregation = Field(default_factory=Aggregation)
    thresholds: list[Threshold] = Field(default_factory=list, max_length=6)
    rolling_points: int | None = Field(default=None, ge=2, le=1000)
    show_marks: bool = True

    @field_validator("x_field")
    @classmethod
    def _x(cls, v: str | None) -> str | None:
        return None if v is None else check_field_path(v)

    @model_validator(mode="after")
    def _kind(self) -> ChartSpec:
        if self.kind == "xy" and not self.x_field:
            raise ValueError("Una gráfica Y frente a X necesita x_field")
        if self.kind == "live" and len({s.node_id for s in self.series}) > 4:
            raise ValueError("En vivo se siguen como máximo 4 nodos a la vez")
        return self


Visibility = Literal["private", "tenant"]


class ChartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility = "private"
    spec: ChartSpec


class ChartUpdate(ChartIn):
    revision: int = Field(ge=1, description="Revisión que se editó (control de concurrencia)")


class ArchiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)


class Chart(BaseModel):
    chart_id: UUID
    tenant_id: str
    name: str
    description: str | None
    visibility: Visibility
    spec_version: int
    spec: ChartSpec
    revision: int
    created_by: int
    created_by_email: str
    created_at: datetime
    updated_at: datetime
    can_edit: bool


class DashboardItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chart_id: UUID
    width: Literal["full", "half"] = "full"


class DashboardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility = "private"
    layout: list[DashboardItem] = Field(default_factory=list, max_length=24)


class DashboardUpdate(DashboardIn):
    revision: int = Field(ge=1)


class Dashboard(BaseModel):
    dashboard_id: UUID
    tenant_id: str
    name: str
    description: str | None
    visibility: Visibility
    layout: list[DashboardItem]
    revision: int
    created_by: int
    created_by_email: str
    created_at: datetime
    updated_at: datetime
    can_edit: bool
    charts: list[Chart] = Field(
        default_factory=list,
        description="Gráficas del tablero visibles para quien lo abre (las demás se omiten)",
    )
    hidden_charts: int = Field(
        default=0, description="Gráficas del tablero que este usuario no puede ver o archivadas"
    )
