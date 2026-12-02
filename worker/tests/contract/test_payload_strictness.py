"""Tamaño, UTF-8 y JSON estricto (ADR-003 §3)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from worker.contract.registry import InMemoryRegistry
from worker.contract.types import Accepted, Rejected, RejectionCode
from worker.contract.validator import validate

MAX_BYTES = 16384


def test_16384_bytes_se_acepta(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    base = topic_for()
    body = json.dumps(make_payload()).encode("utf-8")
    payload = body + b" " * (MAX_BYTES - len(body))
    assert len(payload) == MAX_BYTES

    result = validate(base, payload, registry)
    assert isinstance(result, Accepted), result
    assert result.device_utc is None


def test_16385_bytes_se_rechaza(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    body = json.dumps(make_payload()).encode("utf-8")
    payload = body + b" " * (MAX_BYTES + 1 - len(body))
    assert len(payload) == MAX_BYTES + 1

    result = validate(topic_for(), payload, registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.PAYLOAD_TOO_LARGE


def test_bom_se_rechaza_como_utf8_invalido(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
    encode: Callable[[Any], bytes],
) -> None:
    payload = b"\xef\xbb\xbf" + encode(make_payload())

    result = validate(topic_for(), payload, registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.INVALID_UTF8


def test_bytes_no_utf8_se_rechazan(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    result = validate(topic_for(), b'{"x": "\xff"}', registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.INVALID_UTF8


def test_nan_e_infinity_no_son_json(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    # 1e400 y -1e400 desbordan a ±inf al parsear: también deben rechazarse.
    for literal in (b"NaN", b"Infinity", b"-Infinity", b"1e400", b"-1e400"):
        payload = b'{"schema_version": "1.0", "x": ' + literal + b"}"
        result = validate(topic_for(), payload, registry)
        assert isinstance(result, Rejected), literal
        assert result.code is RejectionCode.INVALID_JSON, literal


def test_raiz_no_objeto_es_json_invalido(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    for payload in (b"[]", b"null", b'"texto"', b"42"):
        result = validate(topic_for(), payload, registry)
        assert isinstance(result, Rejected), payload
        assert result.code is RejectionCode.INVALID_JSON, payload


def test_json_malformado_es_invalido(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    result = validate(topic_for(), b'{"a": }', registry)

    assert isinstance(result, Rejected)
    assert result.code is RejectionCode.INVALID_JSON


def test_u0000_se_rechaza_y_no_contamina_la_identidad(
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    # JSONB y TEXT de PostgreSQL no admiten U+0000: aceptarlo bloquearía la cola.
    for payload in (
        b'{"schema_version": "1.0", "data": {"x": "a\\u0000b"}}',
        b'{"schema_version": "1.0", "data": {"a\\u0000": 1}}',
        b'{"schema_version": "1.0", "node": {"id": "n\\u0000", "boot_counter": 1}}',
    ):
        result = validate(topic_for(), payload, registry)
        assert isinstance(result, Rejected), payload
        assert result.code is RejectionCode.INVALID_JSON, payload
        assert result.node_id is None or "\x00" not in result.node_id


def test_sustituto_aislado_y_entero_enorme_se_rechazan(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    # Detectados por Codex en T2.6: pasaban validate y luego fallaban JSONB o JCS.
    base = json.dumps(make_payload())
    surrogate = base.replace('"data": {', '"data": {"s": "\\ud800", ', 1).encode()
    result = validate(topic_for(), surrogate, registry)
    assert isinstance(result, Rejected) and result.code is RejectionCode.INVALID_JSON

    for data, code in (
        (br'{"\ud800":1}', RejectionCode.INVALID_JSON),
        (br'{"\ud800":1,"\ud800":2}', RejectionCode.DUPLICATE_KEYS),
    ):
        result = validate(topic_for(), b'{"data":' + data + b"}", registry)
        assert isinstance(result, Rejected) and result.code is code
        assert result.detail["path"] == r'$.data["\ud800"]'

    payload = make_payload()
    payload["data"]["temperature_c"] = 2**53
    result = validate(topic_for(), json.dumps(payload).encode(), registry)
    assert isinstance(result, Rejected) and result.code is RejectionCode.ENVELOPE_INVALID

    payload["data"]["temperature_c"] = 2**53 - 1
    assert isinstance(validate(topic_for(), json.dumps(payload).encode(), registry), Accepted)


def test_salto_de_linea_final_no_pasa_los_patrones_del_sobre(
    make_payload: Callable[[], dict[str, Any]],
    registry: InMemoryRegistry,
    topic_for: Callable[..., str],
) -> None:
    # En Python, "$" casa antes de un "\\n" final; el sobre debe rechazarlo.
    for path, value in (("schema_version", "1.0\n"), ("device_type.id", "generic-env\n")):
        payload = make_payload()
        target = payload
        *parents, leaf = path.split(".")
        for key in parents:
            target = target[key]
        target[leaf] = value
        result = validate(topic_for(), json.dumps(payload).encode(), registry)
        assert isinstance(result, Rejected), path
