"""Validador del contrato de mensajes v1 (ADR-003 §2, §3, §4 y §8).

El primer rechazo gana en el orden documentado en la tarea T2.3 y en el ADR.
Las excepciones del registro se propagan para permitir la reentrega (ADR-004 §4).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, cast

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError, ValidationError
from jsonschema.protocols import Validator

from worker.contract.registry import Registry
from worker.contract.schemas import envelope_schema
from worker.contract.types import (
    Accepted,
    Identity,
    Rejected,
    RejectionCode,
    TimeQuality,
    TopicInfo,
    TopicKind,
)

_SLUG = r"[a-z0-9][a-z0-9-]{2,63}"
_TOPIC_RE = re.compile(
    rf"^iot/v1/(?P<tenant>{_SLUG})/(?P<node>{_SLUG})/(?P<kind>telemetry|status)$"
)
_SCHEMA_VERSION_RE = re.compile(r"^1\.(0|[1-9][0-9]{0,3})$")
_VERSION_LIKE_RE = re.compile(r"^\d+\.\d+$")
_UTC_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$"
)

_SOURCE_QUALITY: dict[str, TimeQuality] = {
    "NTP": TimeQuality.SYNCED,
    "GPS": TimeQuality.SYNCED,
    "RTC": TimeQuality.UNSYNCED,
    "ESTIMATED": TimeQuality.UNSYNCED,
    "NONE": TimeQuality.NO_DEVICE_TIME,
}
_SOURCES_WITH_UTC = frozenset({"NTP", "GPS", "RTC", "ESTIMATED"})

# Los stubs de jsonschema todavía no tipan validators.extend.
def _anchored_pattern(
    validator: Any, pattern: str, instance: Any, schema: Any
) -> Iterator[ValidationError]:
    """``pattern`` en el que ``$`` no admite un salto de línea final.

    JSON Schema usa ``re.search`` y en Python ``$`` también casa antes de un
    ``\\n`` final: ``"1.0\\n"`` o ``"lab-a-node-001\\n"`` pasarían el sobre.
    """
    if not isinstance(instance, str):
        return
    found = re.search(pattern, instance)
    if found is None or (pattern.endswith("$") and found.end() != len(instance)):
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


_StrictEnvelopeValidator: type[Validator] = validators.extend(  # type: ignore[no-untyped-call]
    Draft202012Validator,
    validators={"pattern": _anchored_pattern},
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
        "integer", lambda _checker, value: isinstance(value, int) and not isinstance(value, bool)
    ),
)


class _PairsObject:
    """Objeto JSON con sus pares crudos, para detectar claves duplicadas."""

    __slots__ = ("pairs",)

    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        self.pairs = pairs


class _NonFiniteNumberError(ValueError):
    """``NaN`` o ``Infinity``: no son JSON válido (ADR-003 §3)."""


def _reject_constant(name: str) -> Any:
    raise _NonFiniteNumberError(name)


def _parse_finite_float(literal: str) -> float:
    # Un literal como 1e400 desborda a inf: no es representable en JSONB ni en JCS,
    # así que se rechaza como NaN/Infinity en vez de envenenar la cola de ingesta.
    value = float(literal)
    if not math.isfinite(value):
        raise _NonFiniteNumberError(literal)
    return value


def _parse_json(text: str) -> Any:
    return json.loads(
        text,
        object_pairs_hook=_PairsObject,
        parse_constant=_reject_constant,
        parse_float=_parse_finite_float,
    )


def _child_path(path: str, key: str) -> str:
    if key.isidentifier():
        return f"{path}.{key}"
    return f"{path}[{json.dumps(key, ensure_ascii=_bad_string(key))}]"


def _find_duplicate(value: Any, path: str) -> tuple[str, str] | None:
    """Busca la primera clave duplicada en orden de documento."""
    if isinstance(value, _PairsObject):
        seen: set[str] = set()
        for key, item in value.pairs:
            if key in seen:
                return path, key
            seen.add(key)
            duplicate = _find_duplicate(item, _child_path(path, key))
            if duplicate is not None:
                return duplicate
    elif isinstance(value, list):
        for index, item in enumerate(value):
            duplicate = _find_duplicate(item, f"{path}[{index}]")
            if duplicate is not None:
                return duplicate
    return None


def _unwrap(value: Any) -> Any:
    """Convierte los objetos de ``_PairsObject`` en ``dict`` normales."""
    if isinstance(value, _PairsObject):
        return {key: _unwrap(item) for key, item in value.pairs}
    if isinstance(value, list):
        return [_unwrap(item) for item in value]
    return value


def _read_str(value: Any) -> str | None:
    # U+0000 no cabe en una columna TEXT de PostgreSQL: no se usa como identidad.
    return value if isinstance(value, str) and not _bad_string(value) else None


_MAX_SAFE_INT = 9007199254740991  # 2**53 - 1 (ADR-003 §3)


def _bad_string(text: str) -> bool:
    """U+0000 o sustitutos UTF-16 aislados: válidos como escapes JSON, pero
    PostgreSQL no los admite en JSONB ni en TEXT."""
    return any(ch == "\x00" or "\ud800" <= ch <= "\udfff" for ch in text)


def _find_unstorable(value: Any, path: str) -> tuple[str, str] | None:
    """Busca valores que no se pueden guardar ni canonicalizar (JSONB, JCS).

    Devuelve ``(ruta, motivo)`` con motivo ``"string"`` o ``"integer"``.
    """
    if isinstance(value, str):
        return (path, "string") if _bad_string(value) else None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return (path, "integer") if abs(value) > _MAX_SAFE_INT else None
    if isinstance(value, dict):
        for key, item in value.items():
            child = _child_path(path, key)
            if _bad_string(key):
                return child, "string"
            found = _find_unstorable(item, child)
            if found is not None:
                return found
    if isinstance(value, list):
        for index, item in enumerate(value):
            found = _find_unstorable(item, f"{path}[{index}]")
            if found is not None:
                return found
    return None


def _read_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_SAFE_INT:
        return value
    return None


def _identity_fields(document: Any) -> tuple[str | None, int | None, int | None]:
    """Lee la identidad best-effort, sin exigir que el resto sea válido."""
    if not isinstance(document, dict):
        return None, None, None
    node = document.get("node")
    sampling = document.get("sampling")
    node_id = _read_str(node.get("id")) if isinstance(node, dict) else None
    boot_counter = _read_int(node.get("boot_counter")) if isinstance(node, dict) else None
    sample_sequence = (
        _read_int(sampling.get("sample_sequence")) if isinstance(sampling, dict) else None
    )
    return node_id, boot_counter, sample_sequence


def _best_effort_identity(payload: bytes) -> tuple[str | None, int | None, int | None]:
    """Intenta extraer la identidad de un payload que aún no se ha validado."""
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return None, None, None
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return None, None, None
    return _identity_fields(document)


def _topic_node_hint(topic: str) -> str | None:
    parts = topic.split("/")
    if len(parts) >= 4 and parts[3]:
        return parts[3]
    return None


def _json_path(parts: Iterable[object]) -> str:
    path = "$"
    for part in parts:
        if isinstance(part, int) and not isinstance(part, bool):
            path += f"[{part}]"
        else:
            path += f".{part}"
    return path


def _error_sort_key(error: ValidationError) -> tuple[tuple[str, ...], str]:
    return tuple(str(part) for part in error.absolute_path), error.message


def _first_error(
    validator: Validator, instance: Any
) -> tuple[tuple[object, ...], str] | None:
    """Devuelve ``(partes de ruta, mensaje)`` del primer error determinista."""
    errors = sorted(validator.iter_errors(instance), key=_error_sort_key)
    if not errors:
        return None
    first = errors[0]
    return tuple(first.absolute_path), first.message


@lru_cache(maxsize=1)
def _envelope_validator() -> Validator:
    return _StrictEnvelopeValidator(dict(envelope_schema()))


def _parse_utc(value: str) -> datetime:
    """Convierte el RFC 3339 del contrato (UTC con ``Z``) en ``datetime``."""
    base = value[:-1]
    if "." in base:
        parsed = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S.%f")
    else:
        parsed = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S")
    return parsed.replace(tzinfo=UTC)


def _check_time(document: Mapping[str, Any]) -> tuple[str, str] | None:
    """Comprueba coherencia entre ``time.source`` y ``time.device_utc``."""
    time_object = document.get("time")
    if not isinstance(time_object, dict):
        return None
    source = time_object.get("source")
    if source == "NONE":
        if time_object.get("device_utc") is not None:
            return (
                "$.time.device_utc",
                "con source NONE, device_utc debe omitirse o ser null",
            )
        return None
    if isinstance(source, str) and source in _SOURCES_WITH_UTC:
        value = time_object.get("device_utc")
        if value is None:
            return (
                "$.time.device_utc",
                f"con source {source}, device_utc es obligatorio",
            )
        if isinstance(value, str) and _UTC_RE.fullmatch(value):
            try:
                _parse_utc(value)
            except ValueError:
                return (
                    "$.time.device_utc",
                    "device_utc tiene formato correcto pero no es una fecha válida",
                )
    return None


def _rejected(
    code: RejectionCode,
    detail: dict[str, Any],
    *,
    topic_node_id: str | None = None,
    node_id: str | None = None,
    boot_counter: int | None = None,
    sample_sequence: int | None = None,
) -> Rejected:
    return Rejected(
        code=code,
        detail=detail,
        topic_node_id=topic_node_id,
        node_id=node_id,
        boot_counter=boot_counter,
        sample_sequence=sample_sequence,
    )


def _rejected_from_payload(
    code: RejectionCode,
    payload: bytes,
    detail: dict[str, Any],
    *,
    topic_node_id: str | None = None,
) -> Rejected:
    node_id, boot_counter, sample_sequence = _best_effort_identity(payload)
    return _rejected(
        code,
        detail,
        topic_node_id=topic_node_id,
        node_id=node_id,
        boot_counter=boot_counter,
        sample_sequence=sample_sequence,
    )


def _rejected_from_document(
    code: RejectionCode,
    document: Any,
    detail: dict[str, Any],
    *,
    topic_node_id: str | None = None,
) -> Rejected:
    node_id, boot_counter, sample_sequence = _identity_fields(document)
    return _rejected(
        code,
        detail,
        topic_node_id=topic_node_id,
        node_id=node_id,
        boot_counter=boot_counter,
        sample_sequence=sample_sequence,
    )


def _parse_envelope(
    topic: str,
    payload: bytes,
    max_bytes: int,
) -> tuple[TopicInfo, dict[str, Any]] | Rejected:
    # 1. Tamaño (ADR-003 §3).
    if len(payload) > max_bytes:
        return _rejected_from_payload(
            RejectionCode.PAYLOAD_TOO_LARGE,
            payload,
            {
                "path": "",
                "message": f"el payload tiene {len(payload)} bytes y el máximo es {max_bytes}",
            },
            topic_node_id=_topic_node_hint(topic),
        )

    # 2. UTF-8 estricto y sin BOM.
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return _rejected_from_payload(
            RejectionCode.INVALID_UTF8,
            payload,
            {"path": "", "message": "el payload no es UTF-8 válido"},
            topic_node_id=_topic_node_hint(topic),
        )
    if text.startswith("\ufeff"):
        return _rejected_from_payload(
            RejectionCode.INVALID_UTF8,
            payload,
            {"path": "", "message": "el payload no puede empezar con BOM"},
            topic_node_id=_topic_node_hint(topic),
        )

    # 3. Topic.
    match = _TOPIC_RE.fullmatch(topic)
    if match is None:
        return _rejected_from_payload(
            RejectionCode.TOPIC_INVALID,
            payload,
            {
                "path": "topic",
                "message": "el topic no cumple iot/v1/{tenant}/{node}/{telemetry|status}",
            },
            topic_node_id=_topic_node_hint(topic),
        )
    topic_info = TopicInfo(
        tenant_id=match.group("tenant"),
        node_id=match.group("node"),
        kind=cast(TopicKind, match.group("kind")),
    )

    # 4. JSON estricto, sin claves duplicadas y sin números no finitos.
    try:
        raw_document = _parse_json(text)
    except _NonFiniteNumberError:
        return _rejected_from_payload(
            RejectionCode.INVALID_JSON,
            payload,
            {"path": "", "message": "NaN e Infinity no son JSON válido"},
            topic_node_id=topic_info.node_id,
        )
    except (ValueError, RecursionError):
        return _rejected_from_payload(
            RejectionCode.INVALID_JSON,
            payload,
            {"path": "", "message": "el payload no es JSON válido"},
            topic_node_id=topic_info.node_id,
        )
    duplicate = _find_duplicate(raw_document, "$")
    if duplicate is not None:
        duplicate_path, duplicate_key = duplicate
        return _rejected_from_payload(
            RejectionCode.DUPLICATE_KEYS,
            payload,
            {
                "path": _child_path(duplicate_path, duplicate_key),
                "message": f"clave duplicada: {duplicate_key!r}",
            },
            topic_node_id=topic_info.node_id,
        )
    if not isinstance(raw_document, _PairsObject):
        return _rejected_from_payload(
            RejectionCode.INVALID_JSON,
            payload,
            {"path": "$", "message": "la raíz del JSON debe ser un objeto"},
            topic_node_id=topic_info.node_id,
        )
    document = cast(dict[str, Any], _unwrap(raw_document))
    unstorable = _find_unstorable(document, "$")
    if unstorable is not None:
        # Si se aceptaran, el INSERT en JSONB o la huella JCS fallarían en cada
        # reentrega (mensaje venenoso). Los bytes se conservan en raw_messages.
        bad_path, reason = unstorable
        if reason == "string":
            return _rejected_from_document(
                RejectionCode.INVALID_JSON,
                document,
                {
                    "path": bad_path,
                    "message": "cadena con U+0000 o sustituto UTF-16 aislado, "
                    "no representable en JSONB",
                },
                topic_node_id=topic_info.node_id,
            )
        return _rejected_from_document(
            RejectionCode.ENVELOPE_INVALID,
            document,
            {"path": bad_path, "message": "entero fuera de ±(2^53−1) (ADR-003 §3)"},
            topic_node_id=topic_info.node_id,
        )

    # 5. Versión del contrato.
    schema_version = document.get("schema_version")
    if (
        isinstance(schema_version, str)
        and not _SCHEMA_VERSION_RE.fullmatch(schema_version)
        and _VERSION_LIKE_RE.fullmatch(schema_version)
    ):
        return _rejected_from_document(
            RejectionCode.UNSUPPORTED_SCHEMA_VERSION,
            document,
            {
                "path": "$.schema_version",
                "message": f"versión de contrato no soportada: {schema_version!r}",
            },
            topic_node_id=topic_info.node_id,
        )

    # 6. Coherencia temporal declarada (ADR-003 §4).
    time_problem = _check_time(document)
    if time_problem is not None:
        time_path, time_message = time_problem
        return _rejected_from_document(
            RejectionCode.TIME_INCONSISTENT,
            document,
            {"path": time_path, "message": time_message},
            topic_node_id=topic_info.node_id,
        )

    # 7. Sobre contra el esquema normativo.
    envelope_problem = _first_error(_envelope_validator(), document)
    if envelope_problem is not None:
        envelope_parts, envelope_message = envelope_problem
        return _rejected_from_document(
            RejectionCode.ENVELOPE_INVALID,
            document,
            {"path": _json_path(envelope_parts), "message": envelope_message},
            topic_node_id=topic_info.node_id,
        )
    message_type = cast(str, document["message_type"])
    if message_type != topic_info.kind:
        return _rejected_from_document(
            RejectionCode.ENVELOPE_INVALID,
            document,
            {
                "path": "$.message_type",
                "message": (
                    f"message_type {message_type!r} no coincide con el topic "
                    f"{topic_info.kind!r}"
                ),
            },
            topic_node_id=topic_info.node_id,
        )

    # 8. Coherencia del nodo del sobre con el topic.
    node_object = cast(dict[str, Any], document["node"])
    payload_node_id = cast(str, node_object["id"])
    if topic_info.node_id != payload_node_id:
        return _rejected_from_document(
            RejectionCode.TOPIC_NODE_MISMATCH,
            document,
            {
                "path": "$.node.id",
                "message": (
                    f"node.id {payload_node_id!r} no coincide con el topic "
                    f"{topic_info.node_id!r}"
                ),
            },
            topic_node_id=topic_info.node_id,
        )

    return topic_info, document


def validate(
    topic: str,
    payload: bytes,
    registry: Registry,
    *,
    max_bytes: int = 16384,
) -> Accepted | Rejected:
    """Valida un mensaje v1.

    Nunca lanza por el contenido del mensaje; propaga las excepciones del registro.

    El primer fallo gana en este orden: tamaño, UTF-8, topic, JSON, versión,
    tiempo, sobre, registro, esquema de ``data`` y calidad temporal.
    """
    try:
        envelope = _parse_envelope(topic, payload, max_bytes)
    except Exception as error:  # noqa: BLE001 - los fallos de análisis son rechazos
        return _rejected_from_payload(
            RejectionCode.ENVELOPE_INVALID,
            payload,
            {"message": f"error interno del validador: {type(error).__name__}"},
            topic_node_id=_topic_node_hint(topic),
        )
    if isinstance(envelope, Rejected):
        return envelope
    topic_info, document = envelope

    node_info = registry.get_node(topic_info.node_id)
    if node_info is None:
        return _rejected_from_document(
            RejectionCode.UNKNOWN_NODE,
            document,
            {"path": "$.node.id", "message": f"nodo no registrado: {topic_info.node_id!r}"},
            topic_node_id=topic_info.node_id,
        )
    if node_info.status == "retired":
        return _rejected_from_document(
            RejectionCode.NODE_RETIRED,
            document,
            {"path": "$.node.id", "message": f"nodo dado de baja: {topic_info.node_id!r}"},
            topic_node_id=topic_info.node_id,
        )
    if topic_info.tenant_id != node_info.tenant_id:
        return _rejected_from_document(
            RejectionCode.TOPIC_TENANT_MISMATCH,
            document,
            {
                "path": "topic",
                "message": (
                    f"tenant del topic {topic_info.tenant_id!r} no coincide con el "
                    f"del nodo {node_info.tenant_id!r}"
                ),
            },
            topic_node_id=topic_info.node_id,
        )

    device_type_object = cast(dict[str, Any], document["device_type"])
    payload_device_type_id = cast(str, device_type_object["id"])
    payload_device_type_version = cast(int, device_type_object["version"])
    if (
        payload_device_type_id != node_info.device_type_id
        or payload_device_type_version != node_info.device_type_version
    ):
        return _rejected_from_document(
            RejectionCode.DEVICE_TYPE_MISMATCH,
            document,
            {
                "path": "$.device_type",
                "message": (
                    "device_type del payload "
                    f"({payload_device_type_id!r}, {payload_device_type_version}) "
                    "no coincide con el registrado "
                    f"({node_info.device_type_id!r}, {node_info.device_type_version})"
                ),
            },
            topic_node_id=topic_info.node_id,
        )

    data_schema = None
    if topic_info.kind == "telemetry":
        data_schema = registry.get_data_schema(
            node_info.device_type_id, node_info.device_type_version
        )

    try:
        return _validate_data_and_build_accepted(topic_info, document, data_schema)
    except Exception as error:  # noqa: BLE001 - los fallos de análisis son rechazos
        return _rejected_from_document(
            RejectionCode.ENVELOPE_INVALID,
            document,
            {"message": f"error interno del validador: {type(error).__name__}"},
            topic_node_id=topic_info.node_id,
        )


def _validate_data_and_build_accepted(
    topic_info: TopicInfo,
    document: dict[str, Any],
    data_schema: Mapping[str, Any] | None,
) -> Accepted | Rejected:
    device_type = cast(dict[str, Any], document["device_type"])
    device_type_id = cast(str, device_type["id"])
    device_type_version = cast(int, device_type["version"])

    # 9. Esquema de ``data``: solo telemetría; ``status`` deja ``data`` libre.
    if topic_info.kind == "telemetry":
        if data_schema is None:
            return _rejected_from_document(
                RejectionCode.DATA_SCHEMA_INVALID,
                document,
                {
                    "path": "$.data",
                    "message": (
                        "no hay esquema registrado para "
                        f"({device_type_id!r}, {device_type_version})"
                    ),
                },
                topic_node_id=topic_info.node_id,
            )
        try:
            data_validator = Draft202012Validator(dict(data_schema))
            data_problem = _first_error(data_validator, document["data"])
        except SchemaError as error:
            return _rejected_from_document(
                RejectionCode.DATA_SCHEMA_INVALID,
                document,
                {
                    "path": "$.data",
                    "message": f"esquema de data inválido: {error.message}",
                },
                topic_node_id=topic_info.node_id,
            )
        if data_problem is not None:
            data_parts, data_message = data_problem
            return _rejected_from_document(
                RejectionCode.DATA_SCHEMA_INVALID,
                document,
                {
                    "path": _json_path(("data", *data_parts)),
                    "message": data_message,
                },
                topic_node_id=topic_info.node_id,
            )

    # 10. Calidad temporal y tiempo del dispositivo (ADR-003 §4).
    time_quality: TimeQuality | None = None
    device_utc_raw: str | None = None
    device_utc: datetime | None = None
    time_object = document.get("time")
    if isinstance(time_object, dict):
        source = time_object.get("source")
        if isinstance(source, str):
            time_quality = _SOURCE_QUALITY.get(source)
        value = time_object.get("device_utc")
        if isinstance(value, str):
            device_utc_raw = value
            device_utc = _parse_utc(value)

    identity: Identity | None = None
    if topic_info.kind == "telemetry":
        node_object = cast(dict[str, Any], document["node"])
        sampling_object = cast(dict[str, Any], document["sampling"])
        identity = Identity(
            node_id=topic_info.node_id,
            boot_counter=cast(int, node_object["boot_counter"]),
            sample_sequence=cast(int, sampling_object["sample_sequence"]),
        )

    return Accepted(
        topic=topic_info,
        message_type=topic_info.kind,
        envelope=document,
        identity=identity,
        time_quality=time_quality,
        device_utc_raw=device_utc_raw,
        device_utc=device_utc,
        schema_version=cast(str, document["schema_version"]),
        device_type_id=device_type_id,
        device_type_version=device_type_version,
        delivery_type=cast(str, cast(dict[str, Any], document["delivery"])["type"]),
    )
