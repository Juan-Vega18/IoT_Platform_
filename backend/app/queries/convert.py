"""Conversión de filas SQL a modelos de respuesta."""

from __future__ import annotations

from typing import Any

from .params import utc_iso
from .schemas import AuditEvent, Observation, RawMessage


def hexb(value: bytes | memoryview | None) -> str | None:
    return bytes(value).hex() if value is not None else None


def observation(row: Any, *, include_data: bool = True) -> Observation:
    return Observation(
        observation_id=row.observation_id,
        node_id=row.node_id,
        boot_counter=row.boot_counter,
        sample_sequence=row.sample_sequence,
        first_raw_message_id=row.first_raw_message_id,
        device_type_id=row.device_type_id,
        device_type_version=row.device_type_version,
        schema_version=row.schema_version,
        delivery_type=row.delivery_type,
        time_source=row.time_source,
        time_quality=row.time_quality,
        device_utc_raw=row.device_utc_raw,
        device_utc=utc_iso(row.device_utc),
        device_uptime_ms=row.device_uptime_ms,
        time_uncertainty_ms=row.time_uncertainty_ms,
        server_received_at=utc_iso(row.server_received_at) or "",
        persisted_at=utc_iso(row.persisted_at) or "",
        server_minus_device_ms=row.server_minus_device_ms,
        observation_sha256=hexb(row.observation_sha256) or "",
        data=row.data if include_data else None,
        receptions=row.receptions,
        classification=row.classification,
    )


RAW_COLUMNS = """
    r.raw_message_id, r.server_received_at, r.persisted_at, r.receiver_id, r.broker_id,
    r.topic, r.mqtt_qos, r.mqtt_retain, r.mqtt_dup, r.payload_sha256, r.payload_size,
    r.validation_status, r.rejection_code, r.rejection_detail, r.node_id, r.boot_counter,
    r.sample_sequence, r.classification, r.observation_id
"""


def raw_fields(row: Any) -> dict[str, Any]:
    return {
        "raw_message_id": row.raw_message_id,
        "server_received_at": utc_iso(row.server_received_at),
        "persisted_at": utc_iso(row.persisted_at),
        "receiver_id": row.receiver_id,
        "broker_id": row.broker_id,
        "topic": row.topic,
        "mqtt_qos": row.mqtt_qos,
        "mqtt_retain": row.mqtt_retain,
        "mqtt_dup": row.mqtt_dup,
        "payload_sha256": hexb(row.payload_sha256),
        "payload_size": row.payload_size,
        "validation_status": row.validation_status,
        "rejection_code": row.rejection_code,
        "rejection_detail": row.rejection_detail,
        "node_id": row.node_id,
        "boot_counter": row.boot_counter,
        "sample_sequence": row.sample_sequence,
        "classification": row.classification,
        "observation_id": row.observation_id,
    }


def raw_message(row: Any) -> RawMessage:
    return RawMessage(**raw_fields(row))


def audit_event(row: Any) -> AuditEvent:
    return AuditEvent(
        audit_event_id=row.audit_event_id,
        occurred_at=utc_iso(row.occurred_at) or "",
        actor_type=row.actor_type,
        actor_id=row.actor_id,
        event_type=row.event_type,
        severity=row.severity,
        tenant_id=row.tenant_id,
        node_id=row.node_id,
        raw_message_id=row.raw_message_id,
        observation_id=row.observation_id,
        details=row.details or {},
    )
