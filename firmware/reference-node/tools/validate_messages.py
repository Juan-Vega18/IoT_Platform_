#!/usr/bin/env python3
"""Valida los mensajes que genera el firmware contra el contrato v1 (ADR-003).

Uso: python3 validate_messages.py <dir_mensajes> <repo_root>

Comprueba, por cada *.json:
  - UTF-8, objeto JSON, sin claves duplicadas en ningún nivel, <= 16 KiB;
  - sobre contra docs/contracts/v1/envelope.schema.json;
  - `data` de telemetría contra el esquema de su device_type;
  - enteros dentro de +-(2^53-1).
Es una aproximación local hasta que exista el validador del worker (T2.3).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

MAX_BYTES = 16 * 1024
MAX_SAFE = 2**53 - 1


def no_dupes(pairs):
    keys = [k for k, _ in pairs]
    dup = {k for k in keys if keys.count(k) > 1}
    if dup:
        raise ValueError(f"claves duplicadas: {sorted(dup)}")
    return dict(pairs)


def ints_in_range(node, path="$"):
    if isinstance(node, bool):
        return
    if isinstance(node, int) and abs(node) > MAX_SAFE:
        raise ValueError(f"entero fuera de rango en {path}")
    if isinstance(node, dict):
        for k, v in node.items():
            ints_in_range(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            ints_in_range(v, f"{path}[{i}]")


def main() -> int:
    msg_dir, root = Path(sys.argv[1]), Path(sys.argv[2])
    contracts = root / "docs" / "contracts" / "v1"
    envelope = Draft202012Validator(
        json.loads((contracts / "envelope.schema.json").read_text()),
        format_checker=FormatChecker(),
    )
    files = sorted(msg_dir.glob("*.json"))
    if not files:
        print("no hay mensajes que validar")
        return 1
    failures = 0
    for f in files:
        raw = f.read_bytes()
        try:
            if len(raw) > MAX_BYTES:
                raise ValueError("PAYLOAD_TOO_LARGE")
            doc = json.loads(raw.decode("utf-8"), object_pairs_hook=no_dupes)
            ints_in_range(doc)
            errors = [e.message for e in envelope.iter_errors(doc)]
            if doc.get("message_type") == "telemetry" and not errors:
                dt = doc["device_type"]
                schema_path = contracts / "device-types" / f"{dt['id']}.v{dt['version']}.schema.json"
                data_v = Draft202012Validator(json.loads(schema_path.read_text()))
                errors += [f"data: {e.message}" for e in data_v.iter_errors(doc["data"])]
            if errors:
                raise ValueError("; ".join(errors))
            print(f"OK    {f.name} ({len(raw)} B)")
        except Exception as exc:  # noqa: BLE001 - se informa y se sigue
            failures += 1
            print(f"FALLO {f.name}: {exc}")
    print(f"{len(files) - failures}/{len(files)} mensajes válidos")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
