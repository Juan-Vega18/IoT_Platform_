"""Modelos de respuesta de la API de consultas.

Siguen el contrato que consume el frontend (``frontend/contract/openapi.yaml``):
los tres tiempos de ADR-004 §1.3 van por separado y con su nombre, y nada se
re-serializa sobre el payload crudo.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Observation(BaseModel):
    observation_id: int
    node_id: str
    boot_counter: int
    sample_sequence: int
    first_raw_message_id: int
    device_type_id: str
    device_type_version: int
    schema_version: str
    delivery_type: str
    time_source: str = Field(description="time.source declarado por el nodo (ADR-003 §3)")
    time_quality: str = Field(description="SYNCED / UNSYNCED / NO_DEVICE_TIME (ADR-003 §4)")
    device_utc_raw: str | None = Field(description="Texto de time.device_utc tal como llegó")
    device_utc: str | None = Field(description="Instante de la toma según el nodo (UTC)")
    device_uptime_ms: int | None
    time_uncertainty_ms: float | None = Field(description="Incertidumbre declarada por el nodo")
    server_received_at: str = Field(description="Callback MQTT del worker (primera recepción)")
    persisted_at: str = Field(description="clock_timestamp() del INSERT (ADR-006)")
    server_minus_device_ms: float | None = Field(
        description="server_received_at − device_utc, calculado en la consulta (nunca guardado)"
    )
    observation_sha256: str = Field(description="Huella JCS de la observación (ADR-003 §6), hex")
    data: dict[str, Any] | None
    receptions: int = Field(description="Veces que llegó esta identidad (1 = sin duplicados)")
    classification: str | None = Field(description="Clasificación de la recepción canónica")


class ObservationPage(BaseModel):
    items: list[Observation]
    next_cursor: str | None = Field(description="Pásalo como ?cursor= para la página siguiente")
    time_basis: str
    order: str
    limit: int


class Reception(BaseModel):
    raw_message_id: int
    server_received_at: str
    receiver_id: str
    broker_id: str
    mqtt_dup: bool
    mqtt_retain: bool
    payload_sha256: str
    payload_size: int
    classification: str | None


class ObservationDetail(Observation):
    reception_list: list[Reception] = Field(
        description="Todas las recepciones enlazadas a esta identidad (canónica, duplicados, "
        "conflictos), en orden de llegada"
    )
    reception_list_truncated: bool


class Field_(BaseModel):
    path: str
    type: str
    unit: str | None = None
    description: str | None = None


class SeriesBoot(BaseModel):
    boot_counter: int
    first_t_ms: int


class SeriesGap(BaseModel):
    boot_counter: int
    from_seq: int = Field(description="Primera secuencia que falta")
    to_seq: int = Field(description="Última secuencia que falta")
    missing_count: int
    from_t_ms: int | None = Field(
        description="Tiempo de la última observación antes del hueco (null si el hueco abre el "
        "arranque o esa observación no tiene tiempo en este eje)"
    )
    to_t_ms: int | None = Field(description="Tiempo de la primera observación después del hueco")


class Series(BaseModel):
    node_id: str
    field: Field_
    time_basis: str
    downsampled: bool = Field(
        description="True si se redujo con min/max por cubeta (sin interpolar)"
    )
    reduction: str | None = Field(description="Método de reducción aplicado, si hubo")
    total_points: int = Field(description="Observaciones en el rango antes de reducir")
    points: list[tuple[int, float | None, int, int, int]] = Field(
        description="[t_ms, valor|null, boot_counter, sample_sequence, observation_id]"
    )
    boots: list[SeriesBoot]
    gaps: list[SeriesGap] = Field(
        description="Huecos actuales (missing_sequences) de los arranques del rango"
    )
    gaps_truncated: bool


class AggregateBucket(BaseModel):
    bucket_start: str
    bucket_end: str
    n_observations: int = Field(description="Observaciones en la ventana")
    n_numeric: int = Field(description="Observaciones con el campo numérico presente")
    min: float | None
    max: float | None
    mean: float | None
    stddev: float | None = Field(description="Desviación típica muestral (n−1)")
    first_at: str
    last_at: str
    time_quality: dict[str, int]


class AggregateResponse(BaseModel):
    node_id: str
    field: str
    time_basis: str
    window_seconds: float
    start: str
    end: str
    buckets: list[AggregateBucket]
    note: str


class Gap(BaseModel):
    first_missing: int
    last_missing: int
    missing_count: int
    detected_at: str | None = None


class BootIntegrity(BaseModel):
    boot_counter: int
    first_sequence: int
    last_sequence: int
    observed: int = Field(description="Identidades distintas guardadas")
    missing_count: int = Field(description="Secuencias que faltan hoy entre 0 y last_sequence")
    gaps: list[Gap] = Field(description="Huecos actuales (vista missing_sequences)")
    gaps_truncated: bool
    filled_gaps: list[Gap] = Field(
        description="Huecos detectados (SEQUENCE_GAP_DETECTED) que hoy ya no faltan del todo"
    )
    duplicates: int
    out_of_order: int
    conflicts: int
    gap_receptions: int = Field(description="Recepciones clasificadas GAP al llegar")
    started_at: str
    last_received_at: str
    reset_reason: str | None
    firmware: str | None
    boot_regression: bool
    time_quality: dict[str, int]
    delivery: dict[str, int]


class IntegrityTotals(BaseModel):
    observed: int
    missing: int
    duplicates: int
    out_of_order: int
    conflicts: int
    rejected: int
    boots: int


class ReceiverOutage(BaseModel):
    from_: str = Field(alias="from", serialization_alias="from")
    to: str | None
    receiver_id: str
    reason: str | None

    model_config = {"populate_by_name": True}


class IntegrityReport(BaseModel):
    node_id: str
    generated_at: str
    status: str = Field(
        description="OK / DEGRADED (faltan datos) / CRITICAL (conflictos o regresión)"
    )
    totals: IntegrityTotals
    boots: list[BootIntegrity]
    rejected_by_code: dict[str, int]
    critical_events: dict[str, int]
    receiver_outages: list[ReceiverOutage]
    limitations: list[str]


class GapRow(Gap):
    boot_counter: int


class GapPage(BaseModel):
    items: list[GapRow]
    next_cursor: str | None
    limit: int


class AuditEvent(BaseModel):
    audit_event_id: int
    occurred_at: str
    actor_type: str
    actor_id: str
    event_type: str
    severity: str
    tenant_id: str | None
    node_id: str | None
    raw_message_id: int | None
    observation_id: int | None
    details: dict[str, Any]


class AuditEventPage(BaseModel):
    items: list[AuditEvent]
    next_cursor: str | None
    limit: int


class RawMessage(BaseModel):
    raw_message_id: int
    server_received_at: str
    persisted_at: str
    receiver_id: str
    broker_id: str
    topic: str
    mqtt_qos: int
    mqtt_retain: bool
    mqtt_dup: bool
    payload_sha256: str
    payload_size: int
    validation_status: str
    rejection_code: str | None
    rejection_detail: Any | None
    node_id: str | None
    boot_counter: int | None
    sample_sequence: int | None
    classification: str | None
    observation_id: int | None


class RawMessagePage(BaseModel):
    items: list[RawMessage]
    next_cursor: str | None
    limit: int


class PayloadIntegrity(BaseModel):
    stored_sha256: str
    computed_sha256: str = Field(description="SHA-256 recalculado por PostgreSQL sobre los bytes")
    sha256_matches: bool
    stored_size: int
    computed_size: int
    size_matches: bool


class RawMessageDetail(RawMessage):
    payload_base64: str = Field(description="Bytes exactos guardados, en base64")
    payload_utf8: str | None = Field(description="Los mismos bytes como texto, si son UTF-8 válido")
    observation_sha256: str | None
    canonical_raw_message_id: int | None = Field(
        description="Si es DUPLICATED o IDENTITY_CONFLICT, la recepción canónica"
    )
    integrity: PayloadIntegrity
