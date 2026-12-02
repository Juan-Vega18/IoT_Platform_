"""Tipos de dispositivo y sus esquemas versionados. Una versión publicada es inmutable
(trigger de ADR-004); para cambiar el esquema se publica ``version + 1``."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_event
from app.core.deps import CurrentUser, get_current_user, get_db, require_platform_admin
from app.schemas import DeviceType, DeviceTypeCreate, Problem, Slug
from app.services.device_types import check_data_schema, schema_sha256

router = APIRouter(prefix="/device-types", tags=["device-types"])

_SELECT = """
    SELECT d.device_type_id, d.version, d.description, d.schema_sha256, d.data_schema,
           d.created_at,
           (SELECT count(*) FROM nodes n
             WHERE n.device_type_id = d.device_type_id
               AND n.device_type_version = d.version) AS node_count
    FROM device_types d
"""


def _to_model(row: Any) -> DeviceType:
    return DeviceType(
        device_type_id=row.device_type_id,
        version=row.version,
        description=row.description,
        schema_sha256=bytes(row.schema_sha256).hex(),
        data_schema=row.data_schema,
        created_at=row.created_at,
        node_count=row.node_count,
    )


@router.get("", response_model=list[DeviceType])
async def list_device_types(
    device_type_id: Slug | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DeviceType]:
    """Todas las versiones publicadas (catálogo global, visible para cualquier usuario)."""
    where = " WHERE d.device_type_id = :id" if device_type_id else ""
    rows = (
        await db.execute(
            text(_SELECT + where + " ORDER BY d.device_type_id, d.version"),
            {"id": device_type_id},
        )
    ).all()
    return [_to_model(r) for r in rows]


@router.get(
    "/{device_type_id}/versions/{version}",
    response_model=DeviceType,
    responses={404: {"model": Problem}},
)
async def get_device_type(
    device_type_id: Slug,
    version: int,
    _: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeviceType:
    row = (
        await db.execute(
            text(_SELECT + " WHERE d.device_type_id = :id AND d.version = :v"),
            {"id": device_type_id, "v": version},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tipo de dispositivo no encontrado")
    return _to_model(row)


async def publish_version(
    db: AsyncSession,
    body: DeviceTypeCreate,
    *,
    actor_type: str,
    actor_id: str,
) -> None:
    """Publica una versión nueva. La usan la API y el CLI de arranque."""
    errors = check_data_schema(body.data_schema)
    if errors:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"title": "Esquema no válido", "errors": errors},
        )
    # Serializa publicaciones del mismo tipo para que "última + 1" sea exacta.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('device_type:' || :id, 0))"),
        {"id": body.device_type_id},
    )
    latest = (
        await db.execute(
            text(
                "SELECT version, schema_sha256 FROM device_types WHERE device_type_id = :id "
                "ORDER BY version DESC LIMIT 1"
            ),
            {"id": body.device_type_id},
        )
    ).one_or_none()
    expected = (latest.version + 1) if latest else 1
    if body.version != expected:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"La siguiente versión de {body.device_type_id} es {expected}; "
            "las versiones publicadas no se editan",
        )
    digest = schema_sha256(body.data_schema)
    if latest is not None and bytes(latest.schema_sha256) == digest:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"El esquema es idéntico a la versión {latest.version}",
        )
    try:
        await db.execute(
            text(
                """
                INSERT INTO device_types
                    (device_type_id, version, data_schema, schema_sha256, description)
                VALUES (:id, :v, CAST(:schema AS jsonb), :sha, :d)
                """
            ),
            {
                "id": body.device_type_id,
                "v": body.version,
                "schema": json.dumps(body.data_schema, ensure_ascii=False),
                "sha": digest,
                "d": body.description,
            },
        )
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Esa versión ya existe") from None
    await record_event(
        db,
        event_type="DEVICE_TYPE_VERSION_PUBLISHED",
        actor_type="user" if actor_type == "user" else "system",
        actor_id=actor_id,
        details={
            "device_type_id": body.device_type_id,
            "version": body.version,
            "schema_sha256": digest.hex(),
        },
    )


@router.post(
    "",
    response_model=DeviceType,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": Problem}, 422: {"model": Problem}},
)
async def create_device_type_version(
    body: DeviceTypeCreate,
    admin: CurrentUser = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> DeviceType:
    await publish_version(db, body, actor_type="user", actor_id=admin.actor_id)
    await db.commit()
    row = (
        await db.execute(
            text(_SELECT + " WHERE d.device_type_id = :id AND d.version = :v"),
            {"id": body.device_type_id, "v": body.version},
        )
    ).one()
    return _to_model(row)
