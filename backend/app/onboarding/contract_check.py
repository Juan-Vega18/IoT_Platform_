"""Validador del contrato v1 para el usuario: ¿lo aceptaría el worker y por qué no?

Usa el MISMO validador que la ingesta (``worker.contract.validator.validate``), con un
registro de solo lectura cargado de la base de datos, y la misma huella JCS. No guarda
nada ni toca MQTT (AGENTS.md §7.6): es una simulación de la decisión del worker.

Además del sí/no, predice la clasificación que tendría la observación con lo que ya
está guardado (misma consulta que ``worker.persistence.repository._classify``) y la
compara con la ficha del nodo (periodo, reloj y firmware esperados).
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.onboarding.schemas import CheckFinding, ContractCheckResult

# Qué significa cada rechazo y cómo arreglarlo (códigos de ADR-004 §5).
EXPLAIN: dict[str, tuple[str, str]] = {
    "PAYLOAD_TOO_LARGE": ("El mensaje supera 16 KiB.", "Envía menos campos o acorta los textos."),
    "INVALID_UTF8": ("Los bytes no son UTF-8 válido.", "Codifica el JSON en UTF-8."),
    "INVALID_JSON": (
        "No es JSON válido (o trae NaN/Infinity).",
        "Revisa comillas, comas y llaves; sin lectura válida envía null, no NaN.",
    ),
    "DUPLICATE_KEYS": (
        "Una clave aparece dos veces en el mismo objeto.",
        "Cada clave una sola vez: el servidor no adivina cuál vale.",
    ),
    "ENVELOPE_INVALID": (
        "El sobre no cumple el contrato v1.",
        "Compara con el JSON de ejemplo: campos obligatorios, tipos y nombres exactos.",
    ),
    "UNSUPPORTED_SCHEMA_VERSION": (
        "schema_version no es una versión 1.x admitida.",
        'Usa "schema_version": "1.0".',
    ),
    "TOPIC_INVALID": (
        "El topic no tiene la forma iot/v1/{tenant}/{node}/telemetry|status.",
        "Publica exactamente en el topic que da la plataforma.",
    ),
    "TOPIC_NODE_MISMATCH": (
        "node.id del mensaje no coincide con el nodo del topic.",
        "node.id y el segmento {node} del topic deben ser el mismo node_id.",
    ),
    "TOPIC_TENANT_MISMATCH": (
        "El tenant del topic no es el del nodo.",
        "Usa el topic completo que da la plataforma (incluye tu tenant).",
    ),
    "UNKNOWN_NODE": (
        "El nodo del topic no está registrado (o no es este nodo).",
        "Publica con el node_id registrado; un node_id nuevo se da de alta primero.",
    ),
    "NODE_RETIRED": (
        "El nodo está dado de baja: su identidad no admite datos nuevos.",
        "Un instrumento nuevo se registra con otro node_id.",
    ),
    "DEVICE_TYPE_MISMATCH": (
        "device_type del mensaje no es el registrado para el nodo.",
        "Envía el id y la versión del tipo con que se registró el nodo.",
    ),
    "DATA_SCHEMA_INVALID": (
        "data no cumple el esquema del tipo de dispositivo.",
        "Usa los nombres, tipos y rangos del esquema; sin lectura válida, null.",
    ),
    "TIME_INCONSISTENT": (
        "El bloque time no es coherente (fuente y hora no casan).",
        "NONE va sin device_utc; NTP, GPS, RTC y ESTIMATED llevan device_utc en UTC con Z.",
    ),
}

Level = Literal["error", "warning", "info", "ok"]

CLASSIFICATION_TEXT: dict[str, tuple[Level, str]] = {
    "NEW": ("ok", "Observación nueva y en orden."),
    "GAP": ("warning", "Se guardaría, pero faltan muestras anteriores de este arranque (hueco)."),
    "OUT_OF_ORDER": ("info", "Rellena un hueco: llega después de una muestra posterior."),
    "DUPLICATED": ("info", "Ya está guardada idéntica: se registraría como reenvío duplicado."),
    "IDENTITY_CONFLICT": (
        "error",
        "Ya existe OTRA observación con esta identidad: conflicto de identidad (crítico).",
    ),
}


class WorkerUnavailable(RuntimeError):
    """El paquete del worker no está instalado junto a la API."""


class _OneNodeRegistry:
    """Registro de solo lectura que conoce un único nodo: el que el usuario puede ver."""

    def __init__(self, node: Any, schema: Mapping[str, Any] | None) -> None:
        self._node = node
        self._schema = schema

    def get_node(self, node_id: str) -> Any:
        return self._node if node_id == self._node.node_id else None

    def get_data_schema(self, device_type_id: str, version: int) -> Mapping[str, Any] | None:
        if (device_type_id, version) == (
            self._node.device_type_id,
            self._node.device_type_version,
        ):
            return self._schema
        return None


def _worker() -> tuple[Any, Any, Any]:
    try:
        validator = importlib.import_module("worker.contract.validator")
        registry = importlib.import_module("worker.contract.registry")
        fingerprint = importlib.import_module("worker.contract.fingerprint")
    except ModuleNotFoundError as exc:  # pragma: no cover - depende de la instalación
        raise WorkerUnavailable(
            "El validador del worker no está instalado junto a la API (pip install ./worker)"
        ) from exc
    return validator.validate, registry.NodeInfo, fingerprint.observation_sha256


async def check_message(
    db: AsyncSession,
    *,
    node: Any,
    payload: bytes,
    topic: str,
    profile: dict[str, Any] | None,
) -> ContractCheckResult:
    validate, node_info_cls, observation_sha256 = _worker()
    schema = (
        await db.execute(
            text("SELECT data_schema FROM device_types WHERE device_type_id = :d AND version = :v"),
            {"d": node.device_type_id, "v": node.device_type_version},
        )
    ).scalar_one_or_none()
    info = node_info_cls(
        node_id=node.node_id,
        tenant_id=node.tenant_id,
        device_type_id=node.device_type_id,
        device_type_version=node.device_type_version,
        status=node.status,
    )
    result = validate(topic, payload, _OneNodeRegistry(info, schema))
    findings: list[CheckFinding] = []

    if not hasattr(result, "envelope"):  # Rejected
        code = str(result.code)
        meaning, hint = EXPLAIN.get(code, ("Rechazado por el contrato.", None))
        detail = result.detail or {}
        findings.append(
            CheckFinding(
                level="error",
                code=code,
                path=detail.get("path"),
                message=f"{meaning} {detail.get('message', '')}".strip(),
                hint=hint,
            )
        )
        identity: dict[str, int | str] | None = None
        if result.boot_counter is not None and result.sample_sequence is not None:
            identity = {
                "node_id": result.node_id or "",
                "boot_counter": result.boot_counter,
                "sample_sequence": result.sample_sequence,
            }
        return ContractCheckResult(
            accepted=False,
            rejection_code=code,
            topic=topic,
            identity=identity,
            findings=findings,
        )

    envelope: dict[str, Any] = result.envelope
    findings.append(
        CheckFinding(level="ok", code="CONTRACT_OK", message="Cumple el contrato v1 y el esquema.")
    )
    if result.message_type == "status":
        findings.append(
            CheckFinding(
                level="info",
                code="STATUS",
                message="Mensaje de estado: no es una observación ni consume sample_sequence.",
            )
        )
        return ContractCheckResult(
            accepted=True,
            rejection_code=None,
            topic=topic,
            message_type="status",
            findings=findings,
        )

    ident = result.identity
    digest: bytes = observation_sha256(envelope)
    row = (
        await db.execute(
            text(
                """
                SELECT canonical.observation_id, canonical.observation_sha256, b.expected,
                       (SELECT max(boot_counter) FROM observations WHERE node_id = :n)
                           AS max_known
                FROM (SELECT coalesce(max(sample_sequence) + 1, 0) AS expected
                      FROM observations WHERE node_id = :n AND boot_counter = :b) AS b
                LEFT JOIN observations canonical
                    ON canonical.node_id = :n AND canonical.boot_counter = :b
                   AND canonical.sample_sequence = :s
                """
            ),
            {"n": ident.node_id, "b": ident.boot_counter, "s": ident.sample_sequence},
        )
    ).one()
    if row.observation_id is None:
        if ident.sample_sequence == row.expected:
            predicted = "NEW"
        elif ident.sample_sequence > row.expected:
            predicted = "GAP"
        else:
            predicted = "OUT_OF_ORDER"
    elif bytes(row.observation_sha256) == digest:
        predicted = "DUPLICATED"
    else:
        predicted = "IDENTITY_CONFLICT"
    level, message = CLASSIFICATION_TEXT[predicted]
    if predicted == "GAP":
        message += f" Se esperaba sample_sequence {row.expected}."
    findings.append(CheckFinding(level=level, code=predicted, message=message))

    if row.max_known is not None and ident.boot_counter < row.max_known:
        findings.append(
            CheckFinding(
                level="error",
                code="BOOT_REGRESSION",
                path="$.node.boot_counter",
                message=f"boot_counter {ident.boot_counter} es menor que el mayor visto "
                f"({row.max_known}): el nodo perdió su contador persistente.",
                hint="Guarda boot_counter en memoria no volátil y nunca lo bajes.",
            )
        )
    if ident.boot_counter < node.initial_boot_counter:
        findings.append(
            CheckFinding(
                level="warning",
                code="BOOT_BELOW_INITIAL",
                path="$.node.boot_counter",
                message=f"boot_counter {ident.boot_counter} es menor que el primer arranque "
                f"declarado al registrar el nodo ({node.initial_boot_counter}).",
            )
        )
    findings.extend(_profile_findings(envelope, profile))
    return ContractCheckResult(
        accepted=True,
        rejection_code=None,
        topic=topic,
        message_type="telemetry",
        identity={
            "node_id": ident.node_id,
            "boot_counter": ident.boot_counter,
            "sample_sequence": ident.sample_sequence,
        },
        time_quality=str(result.time_quality) if result.time_quality else None,
        predicted_classification=predicted,
        findings=findings,
        observation_sha256=digest.hex(),
    )


def _profile_findings(
    envelope: dict[str, Any], profile: dict[str, Any] | None
) -> list[CheckFinding]:
    """Diferencias con la ficha del nodo. No son rechazos: el contrato manda."""
    if not profile:
        return []
    out: list[CheckFinding] = []
    sampling = profile.get("sampling") or {}
    hardware = profile.get("hardware") or {}
    expected_period = sampling.get("period_ms")
    period = (envelope.get("sampling") or {}).get("period_ms")
    if expected_period and period is not None and period != expected_period:
        out.append(
            CheckFinding(
                level="warning",
                code="PERIOD_DIFFERS_FROM_PROFILE",
                path="$.sampling.period_ms",
                message=f"period_ms {period} no es el de la ficha ({expected_period}).",
                hint="Corrige el firmware o publica una versión nueva de la ficha.",
            )
        )
    expected_clock = sampling.get("clock_source")
    clock = (envelope.get("time") or {}).get("source")
    if expected_clock and clock and clock != expected_clock:
        out.append(
            CheckFinding(
                level="warning",
                code="CLOCK_DIFFERS_FROM_PROFILE",
                path="$.time.source",
                message=f"time.source {clock} no es la fuente esperada en la ficha "
                f"({expected_clock}).",
            )
        )
    expected_fw = hardware.get("firmware_version")
    fw = (envelope.get("node") or {}).get("firmware")
    if expected_fw and fw and fw != expected_fw:
        out.append(
            CheckFinding(
                level="info",
                code="FIRMWARE_DIFFERS_FROM_PROFILE",
                path="$.node.firmware",
                message=f"firmware {fw!r} no es el de la ficha ({expected_fw!r}).",
            )
        )
    sensor_fields = {s.get("field") for s in profile.get("sensors") or [] if s.get("field")}
    data = envelope.get("data") or {}
    missing = sorted(f for f in sensor_fields if f not in data)
    if missing:
        out.append(
            CheckFinding(
                level="info",
                code="SENSOR_FIELD_MISSING",
                path="$.data",
                message="Campos de sensores de la ficha que no vienen en data: "
                + ", ".join(missing),
            )
        )
    return out
