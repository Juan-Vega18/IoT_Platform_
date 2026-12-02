"""Vectores de RFC 8785 en los que se apoya la huella (ADR-003 §6)."""

from __future__ import annotations

import json
from typing import Any

import pytest
import rfc8785

from worker.contract.fingerprint import canonical_observation

# Ejemplo de RFC 8785 §3.2.3. El valor de ``string`` son los caracteres
# € $ U+000F U+000A A ' B " \ " / (es decir, con dos barras invertidas reales
# entre comillas), que es lo que produce exactamente el JSON de entrada del RFC.
RFC_8785_EXAMPLE: dict[str, Any] = {
    "numbers": [
        333333333.33333329,
        1e30,
        4.50,
        2e-3,
        0.000000000000000000000000001,
    ],
    "string": "\u20ac$\u000f\u000aA'B\"\\\\\"/",
    "literals": [None, True, False],
}

# Salida esperada del RFC, escrita como raw string para conservar los escapes
# tal cual: \u000f y \n deben aparecer escapados en los bytes canónicos.
RFC_8785_EXPECTED = (
    r'''{"literals":[null,true,false],"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'''
    r'''"string":"€$\u000f\nA'B\"\\\\\"/"}'''
)


def test_ejemplo_rfc_8785_3_2_3() -> None:
    assert rfc8785.dumps(RFC_8785_EXAMPLE) == RFC_8785_EXPECTED.encode("utf-8")


# Apéndice B de RFC 8785: serialización de números IEEE-754 de doble precisión.
# 9007199254740992 (2^53) se comprueba como float porque ``rfc8785`` rechaza los
# enteros fuera de ±(2^53−1), que es justo el límite que impone el contrato v1;
# el vector del RFC describe el formato del double, no un entero JSON.
RFC_8785_NUMBERS = [
    (0, "0"),
    (-0.0, "0"),
    (1e21, "1e+21"),
    (1e-7, "1e-7"),
    (float(9007199254740992), "9007199254740992"),
    (4.5, "4.5"),
    (0.002, "0.002"),
    (1e23, "1e+23"),
    (5e-324, "5e-324"),
]


@pytest.mark.parametrize(("value", "expected"), RFC_8785_NUMBERS)
def test_numeros_del_apendice_b(value: float, expected: str) -> None:
    assert rfc8785.dumps(value) == expected.encode("ascii")


def test_orden_de_claves_por_unidades_utf16(
    make_envelope: Any,
) -> None:
    """El orden de claves de JCS es el de UTF-16, no el de puntos de código.

    ``😀`` (U+1F600, subrogado 0xD83D 0xDE00 en UTF-16) ordena **antes** que
    ``ﬁ`` (U+FB01, un solo código UTF-16), aunque su punto de código sea mayor.
    """
    data = {"\r": 0, "1": 1, "\u0080": 2, "ö": 3, "€": 4, "😀": 5, "ﬁ": 6}

    canonical = canonical_observation(make_envelope(data=data))

    # ``data`` es la primera clave del objeto canónico ("data" < "device_type").
    expected_prefix = (
        '{"data":{"\\r":0,"1":1,"\u0080":2,"ö":3,"€":4,"😀":5,"ﬁ":6},'
    ).encode("utf-8")
    assert canonical.startswith(expected_prefix)

    # La prueba explícita que distingue UTF-16 de puntos de código.
    assert canonical.index("😀".encode()) < canonical.index("ﬁ".encode())


def test_la_salida_canonica_es_json_sin_espacios(make_envelope: Any) -> None:
    canonical = canonical_observation(make_envelope())

    # El JSON canónico no lleva espacios ni saltos de línea fuera de los strings
    # (los valores de ``time`` no los contienen).
    assert b"\n" not in canonical
    assert b": " not in canonical
    assert b", " not in canonical
    json.loads(canonical)
