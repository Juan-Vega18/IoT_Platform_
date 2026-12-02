"""Tareas de arranque: crear el primer administrador y publicar los tipos de dispositivo
incluidos en ``docs/contracts/v1/device-types``.

    python -m app.cli create-admin --email admin@example.org      # pide la contraseña
    python -m app.cli seed-device-types --dir ../docs/contracts/v1/device-types

La contraseña se lee de IOT_API_BOOTSTRAP_PASSWORD o por teclado; nunca por argumento.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
import sys
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import text

from app.core.audit import record_event
from app.core.config import get_settings
from app.core.db import create_engine, create_sessionmaker
from app.core.security import hash_password
from app.routers.device_types import publish_version
from app.schemas import DeviceTypeCreate

_FILE_RE = re.compile(r"^(?P<id>[a-z0-9][a-z0-9-]{2,63})\.v(?P<v>[1-9][0-9]*)\.schema\.json$")


async def create_admin(email: str, password: str) -> int:
    settings = get_settings()
    engine = create_engine(settings)
    try:
        async with create_sessionmaker(engine)() as db:
            email = email.lower()
            uid = (
                await db.execute(text("SELECT user_id FROM users WHERE email = :e"), {"e": email})
            ).scalar_one_or_none()
            if uid is None:
                uid = (
                    await db.execute(
                        text(
                            "INSERT INTO users (email, password_hash) VALUES (:e, :h) "
                            "RETURNING user_id"
                        ),
                        {"e": email, "h": hash_password(password)},
                    )
                ).scalar_one()
            await db.execute(
                text("INSERT INTO platform_admins (user_id) VALUES (:u) ON CONFLICT DO NOTHING"),
                {"u": uid},
            )
            await record_event(
                db,
                event_type="PLATFORM_ADMIN_BOOTSTRAPPED",
                actor_type="system",
                actor_id="cli",
                severity="WARNING",
                details={"user_id": uid, "email": email},
            )
            await db.commit()
            return int(uid)
    finally:
        await engine.dispose()


async def seed_device_types(directory: Path) -> list[str]:
    settings = get_settings()
    engine = create_engine(settings)
    published: list[str] = []
    try:
        async with create_sessionmaker(engine)() as db:
            for path in sorted(directory.glob("*.schema.json")):
                match = _FILE_RE.fullmatch(path.name)
                if not match:
                    continue
                exists = (
                    await db.execute(
                        text(
                            "SELECT 1 FROM device_types WHERE device_type_id = :i AND version = :v"
                        ),
                        {"i": match["id"], "v": int(match["v"])},
                    )
                ).scalar_one_or_none()
                if exists:
                    continue
                body = DeviceTypeCreate(
                    device_type_id=match["id"],
                    version=int(match["v"]),
                    description=f"Importado de {path.name}",
                    data_schema=json.loads(path.read_text(encoding="utf-8")),
                )
                try:
                    await publish_version(db, body, actor_type="system", actor_id="cli")
                except HTTPException as exc:
                    raise SystemExit(f"{path.name}: {exc.detail}") from None
                published.append(path.name)
            await db.commit()
    finally:
        await engine.dispose()
    return published


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_admin = sub.add_parser("create-admin")
    p_admin.add_argument("--email", required=True)
    p_seed = sub.add_parser("seed-device-types")
    p_seed.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.cmd == "create-admin":
        password = os.environ.get("IOT_API_BOOTSTRAP_PASSWORD") or getpass.getpass("Contraseña: ")
        if len(password) < 12:
            print("La contraseña debe tener al menos 12 caracteres", file=sys.stderr)
            return 2
        uid = asyncio.run(create_admin(args.email, password))
        print(f"Administrador de plataforma listo: user_id={uid}")
    else:
        names = asyncio.run(seed_device_types(args.dir))
        print("Publicados: " + (", ".join(names) if names else "ninguno (ya existían)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
