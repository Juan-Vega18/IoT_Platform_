"""Da de alta un tenant y sus nodos en un catálogo PostgreSQL ya migrado."""

import argparse
import os
import re
from collections.abc import Sequence
from hashlib import sha256

import psycopg
import rfc8785
from psycopg.types.json import Jsonb

from worker.contract.schemas import bundled_device_type_schemas


def _catalog_id(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", value):
        raise argparse.ArgumentTypeError(
            "Usa de 3 a 64 caracteres en minúscula, dígitos y guiones."
        )
    return value


def seed_catalog(
    database_url: str, tenant: str, nodes: Sequence[str], device_type: tuple[str, int]
) -> None:
    """Inserta el catálogo en una transacción y conserva las altas previas."""
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "INSERT INTO tenants (tenant_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (tenant, tenant),
        )
        for (type_id, version), schema in bundled_device_type_schemas().items():
            # Usa la representación canónica para que el hash sea reproducible desde JSONB.
            digest = sha256(rfc8785.dumps(dict(schema))).digest()
            conn.execute(
                """INSERT INTO device_types (device_type_id, version, data_schema, schema_sha256)
                   VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (type_id, version, Jsonb(schema), digest),
            )
            stored = conn.execute(
                """SELECT schema_sha256 FROM device_types
                   WHERE device_type_id = %s AND version = %s""",
                (type_id, version),
            ).fetchone()
            if stored != (digest,):
                raise ValueError(
                    f"El tipo {type_id}:{version} ya tiene otro SHA-256. "
                    "Una versión publicada es inmutable (ADR-003 §7)."
                )
        for node in nodes:
            expected = (tenant, *device_type)
            conn.execute(
                """INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version)
                   VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (node, *expected),
            )
            registered = conn.execute(
                """SELECT tenant_id, device_type_id, device_type_version
                   FROM nodes WHERE node_id = %s""",
                (node,),
            ).fetchone()
            if registered != expected:
                raise ValueError("El nodo ya pertenece a otro tenant o tipo de dispositivo.")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    device_types = {
        f"{type_id}:{version}": (type_id, version)
        for type_id, version in bundled_device_type_schemas()
    }
    parser.add_argument("--tenant", required=True, type=_catalog_id)
    parser.add_argument("--node", action="append", required=True, type=_catalog_id)
    parser.add_argument("--device-type", required=True, choices=device_types)
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL debe estar definida.")
    try:
        seed_catalog(database_url, args.tenant, args.node, device_types[args.device_type])
    except psycopg.Error as error:
        parser.exit(1, f"No se pudo dar de alta el catálogo ({type(error).__name__}).\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
