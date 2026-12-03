"""Ficha técnica versionada y fotos del nodo (migración ``api_0003``).

Cada versión de la ficha se guarda con su huella SHA-256 de la forma canónica JCS
(RFC 8785), igual que los esquemas de tipos de dispositivo, y deja un evento en
``audit_events`` en la misma transacción.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from typing import Any

import rfc8785
from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import diff, record_event
from app.core.deps import CurrentUser
from app.onboarding.schemas import NodeProfile, NodeProfileIn, Photo

MAX_PHOTO_BYTES = 2 * 1024 * 1024

_MAGIC: dict[str, tuple[bytes, ...]] = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/webp": (b"RIFF",),
}

_PROFILE_SQL = """
SELECT p.node_id, p.version, p.profile, p.profile_sha256, p.photo_id, p.change_note,
       p.created_at, p.created_by, u.email AS created_by_email
FROM node_profiles p LEFT JOIN users u ON u.user_id = p.created_by
"""


def profile_document(profile: NodeProfileIn) -> dict[str, Any]:
    """Forma que se guarda: sin nulos ni listas vacías, para que la huella sea estable."""
    return profile.model_dump(mode="json", exclude_none=True)


def profile_sha256(document: dict[str, Any]) -> bytes:
    return hashlib.sha256(rfc8785.dumps(document)).digest()


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out.update(_flatten(item, f"{prefix}.{key}" if prefix else key))
        return out
    return {prefix: value}


def profile_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Cambios campo a campo (``hardware.board``...). Las listas se comparan enteras."""
    return diff(_flatten(before), _flatten(after))


def decode_photo(content_type: str, data: bytes) -> bytes:
    """Comprueba tamaño y firma del formato; devuelve los bytes tal cual (no se recodifican)."""
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "La foto está vacía")
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "La foto supera 2 MiB; redúcela antes de subirla"
        )
    magic = _MAGIC.get(content_type)
    if magic is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Solo se aceptan JPEG, PNG o WebP"
        )
    ok = any(data.startswith(m) for m in magic)
    if content_type == "image/webp":
        ok = ok and data[8:12] == b"WEBP"
    if not ok:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"El contenido no es un {content_type.split('/')[1].upper()} válido",
        )
    return data


def decode_base64_photo(content_type: str, data_base64: str) -> bytes:
    raw = data_base64.split(",", 1)[1] if data_base64.startswith("data:") else data_base64
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "La foto no es base64 válido"
        ) from None
    return decode_photo(content_type, data)


async def insert_photo(
    db: AsyncSession,
    *,
    tenant_id: str,
    node_id: str,
    content_type: str,
    data: bytes,
    user: CurrentUser,
) -> Photo:
    digest = hashlib.sha256(data).digest()
    row = (
        await db.execute(
            text(
                """
                INSERT INTO node_photos (node_id, content_type, content, sha256, uploaded_by)
                VALUES (:n, :ct, :c, :h, :u)
                RETURNING photo_id, uploaded_at
                """
            ),
            {"n": node_id, "ct": content_type, "c": data, "h": digest, "u": user.user_id},
        )
    ).one()
    await record_event(
        db,
        event_type="NODE_PHOTO_UPLOADED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        node_id=node_id,
        details={
            "photo_id": row.photo_id,
            "content_type": content_type,
            "size_bytes": len(data),
            "sha256": digest.hex(),
        },
    )
    return Photo(
        photo_id=row.photo_id,
        node_id=node_id,
        content_type=content_type,
        size_bytes=len(data),
        sha256=digest.hex(),
        uploaded_at=row.uploaded_at,
        uploaded_by=user.user_id,
    )


def _to_profile(row: Any) -> NodeProfile:
    return NodeProfile(
        node_id=row.node_id,
        version=row.version,
        profile=NodeProfileIn.model_validate(row.profile),
        profile_sha256=bytes(row.profile_sha256).hex(),
        photo_id=row.photo_id,
        change_note=row.change_note,
        created_at=row.created_at,
        created_by=row.created_by,
        created_by_email=row.created_by_email,
    )


async def current_profile(db: AsyncSession, node_id: str) -> NodeProfile | None:
    row = (
        await db.execute(
            text(_PROFILE_SQL + " WHERE p.node_id = :n ORDER BY p.version DESC LIMIT 1"),
            {"n": node_id},
        )
    ).one_or_none()
    return _to_profile(row) if row is not None else None


async def profile_versions(db: AsyncSession, node_id: str) -> list[NodeProfile]:
    rows = (
        await db.execute(
            text(_PROFILE_SQL + " WHERE p.node_id = :n ORDER BY p.version DESC"), {"n": node_id}
        )
    ).all()
    return [_to_profile(r) for r in rows]


async def insert_profile_version(
    db: AsyncSession,
    *,
    tenant_id: str,
    node_id: str,
    profile: NodeProfileIn,
    photo_id: int | None,
    change_note: str | None,
    user: CurrentUser,
    previous: NodeProfile | None,
) -> int:
    """Inserta ``previous.version + 1`` y su evento de auditoría. Devuelve la versión."""
    document = profile_document(profile)
    version = (previous.version if previous else 0) + 1
    digest = profile_sha256(document)
    await db.execute(
        text(
            """
            INSERT INTO node_profiles
                (node_id, version, profile, profile_sha256, photo_id, change_note, created_by)
            VALUES (:n, :v, CAST(:p AS jsonb), :h, :ph, :note, :u)
            """
        ),
        {
            "n": node_id,
            "v": version,
            "p": json.dumps(document, ensure_ascii=False),
            "h": digest,
            "ph": photo_id,
            "note": change_note,
            "u": user.user_id,
        },
    )
    before = profile_document(previous.profile) if previous else {}
    changes = profile_changes(before, document)
    if previous is not None and previous.photo_id != photo_id:
        changes["photo_id"] = {"before": previous.photo_id, "after": photo_id}
    await record_event(
        db,
        event_type="NODE_PROFILE_VERSIONED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        node_id=node_id,
        details={
            "version": version,
            "previous_version": previous.version if previous else None,
            "profile_sha256": digest.hex(),
            "photo_id": photo_id,
            "change_note": change_note,
            "changes": changes,
        },
    )
    return version
