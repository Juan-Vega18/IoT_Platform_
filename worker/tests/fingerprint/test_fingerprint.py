"""Huella de la observación: invariancias, sensibilidad y errores (T2.5)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any, cast

import pytest

from worker.contract.fingerprint import canonical_observation, observation_sha256

Envelope = dict[str, Any]
Mutation = Callable[[Envelope], None]


def _set(path: tuple[str, ...], value: Any) -> Mutation:
    def mutate(envelope: Envelope) -> None:
        target: Any = envelope
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return mutate


def _delete(path: tuple[str, ...]) -> Mutation:
    def mutate(envelope: Envelope) -> None:
        target: Any = envelope
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return mutate


def test_huella_son_32_bytes_y_sha256_de_la_canonicalizacion(envelope: Envelope) -> None:
    digest = observation_sha256(envelope)

    assert isinstance(digest, bytes)
    assert len(digest) == 32
    assert digest == hashlib.sha256(canonical_observation(envelope)).digest()


def test_huella_estable_conocida(envelope: Envelope) -> None:
    """Valor dorado: si cambia el objeto canonicalizado, esta prueba lo detecta."""
    assert (
        observation_sha256(envelope).hex()
        == "8cbe6b4267086a19d4b13d25619620a007de763e02ff8db2b997fab1c259b325"
    )


# --- Lo que NO debe cambiar la huella -------------------------------------

INVARIANTES = [
    pytest.param(_set(("delivery", "type"), "BACKLOG"), id="delivery-type"),
    pytest.param(_set(("delivery", "attempt"), 7), id="delivery-attempt"),
    pytest.param(_delete(("delivery",)), id="delivery-ausente"),
    pytest.param(_set(("ext", "fabricante"), "otro"), id="ext-distinto"),
    pytest.param(_delete(("ext",)), id="ext-ausente"),
    pytest.param(_set(("node", "firmware"), "fw-9.9.9"), id="node-firmware"),
    pytest.param(_delete(("node", "firmware")), id="node-firmware-ausente"),
    pytest.param(_set(("node", "reset_reason"), "WATCHDOG"), id="node-reset_reason"),
    pytest.param(_delete(("node", "reset_reason")), id="node-reset_reason-ausente"),
    pytest.param(_set(("schema_version",), "1.7"), id="schema_version"),
]


@pytest.mark.parametrize("mutate", INVARIANTES)
def test_campos_fuera_de_la_observacion_no_cambian_la_huella(
    envelope: Envelope, mutate: Mutation
) -> None:
    original = observation_sha256(envelope)
    mutate(envelope)

    assert observation_sha256(envelope) == original


def test_orden_de_claves_del_sobre_no_cambia_la_huella(make_envelope: Any) -> None:
    ordered = make_envelope()
    shuffled = {key: ordered[key] for key in reversed(list(ordered))}

    assert observation_sha256(shuffled) == observation_sha256(ordered)


def test_orden_de_claves_anidadas_en_data_no_cambia_la_huella(make_envelope: Any) -> None:
    ordered = make_envelope()
    nested = ordered["data"]["nested"]
    ordered["data"]["nested"] = {key: nested[key] for key in reversed(list(nested))}

    reordered = make_envelope()
    reordered["data"]["nested"] = {key: nested[key] for key in nested}

    assert observation_sha256(ordered) == observation_sha256(reordered)


def test_mismo_float_con_distinta_escritura_da_la_misma_huella(make_envelope: Any) -> None:
    # La huella es sobre la observación ya parseada, no sobre los bytes crudos:
    # 21.5 y 21.50 son el mismo double y dan la misma huella. La integridad de
    # los bytes originales la cubre el payload_sha256 (ADR-003 §6).
    a = make_envelope(data={"temperature_c": 21.5})
    b = make_envelope(data={"temperature_c": 21.50})

    assert canonical_observation(a) == canonical_observation(b)
    assert observation_sha256(a) == observation_sha256(b)


# --- Lo que SÍ debe cambiar la huella -------------------------------------

SENSIBLES = [
    pytest.param(_set(("data", "temperature_c"), 21.50000001), id="data-valor"),
    pytest.param(_set(("data", "temperature_c"), None), id="data-null"),
    pytest.param(_delete(("data", "temperature_c")), id="data-clave-ausente"),
    pytest.param(_set(("data", "nueva"), 1), id="data-clave-nueva"),
    pytest.param(_set(("data", "nested", "a"), 2), id="data-anidado"),
    pytest.param(_set(("time", "source"), "GPS"), id="time-source"),
    pytest.param(
        _set(("time", "device_utc"), "2026-12-02T18:00:00.123457Z"), id="time-device_utc"
    ),
    pytest.param(_set(("time", "uptime_ms"), 3600124), id="time-uptime_ms"),
    pytest.param(_set(("time", "last_sync_utc"), None), id="time-last_sync_utc"),
    pytest.param(_set(("time", "uncertainty_ms"), 2.0), id="time-uncertainty_ms"),
    pytest.param(_delete(("time",)), id="time-ausente"),
    pytest.param(_set(("sampling", "sample_sequence"), 4813), id="sampling-sample_sequence"),
    pytest.param(_set(("sampling", "period_ms"), 30000), id="sampling-period_ms"),
    pytest.param(_delete(("sampling",)), id="sampling-ausente"),
    pytest.param(_set(("device_type", "id"), "enose-v2"), id="device_type-id"),
    pytest.param(_set(("device_type", "version"), 2), id="device_type-version"),
    pytest.param(_set(("node", "boot_counter"), 13), id="node-boot_counter"),
    pytest.param(_set(("node", "id"), "lab-a-node-002"), id="node-id"),
]


@pytest.mark.parametrize("mutate", SENSIBLES)
def test_cambios_en_la_observacion_cambian_la_huella(
    envelope: Envelope, mutate: Mutation
) -> None:
    original = observation_sha256(envelope)
    mutate(envelope)

    assert observation_sha256(envelope) != original


def test_null_y_clave_ausente_en_data_son_distintos(make_envelope: Any) -> None:
    con_null = make_envelope(data={"temperature_c": None})
    sin_clave = make_envelope(data={})

    assert observation_sha256(con_null) != observation_sha256(sin_clave)


def test_sampling_y_time_ausentes_son_sobre_valido(make_envelope: Any) -> None:
    envelope = make_envelope()
    del envelope["sampling"]
    del envelope["time"]

    assert len(observation_sha256(envelope)) == 32


# --- Errores de claves obligatorias ---------------------------------------

OBLIGATORIAS = [
    pytest.param(("node",), "node", id="node"),
    pytest.param(("node", "id"), "node.id", id="node-id"),
    pytest.param(("node", "boot_counter"), "node.boot_counter", id="node-boot_counter"),
    pytest.param(("device_type",), "device_type", id="device_type"),
    pytest.param(("data",), "data", id="data"),
]


@pytest.mark.parametrize(("path", "expected_path"), OBLIGATORIAS)
def test_falta_una_clave_obligatoria_lanza_valueerror(
    envelope: Envelope, path: tuple[str, ...], expected_path: str
) -> None:
    _delete(path)(envelope)

    with pytest.raises(ValueError) as error:
        observation_sha256(envelope)

    message = str(error.value)
    assert "obligatoria" in message
    assert expected_path in message


def test_node_que_no_es_objeto_lanza_valueerror(envelope: Envelope) -> None:
    envelope["node"] = "lab-a-node-001"

    with pytest.raises(ValueError, match="'node' debe ser un objeto JSON"):
        observation_sha256(envelope)


def test_sobre_que_no_es_objeto_lanza_valueerror() -> None:
    with pytest.raises(ValueError, match="objeto JSON"):
        observation_sha256(cast(Any, []))
