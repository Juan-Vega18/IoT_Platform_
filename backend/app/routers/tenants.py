"""Tenants y pertenencias. Un tenant no se borra ni cambia de identificador."""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_event
from app.core.deps import (
    CurrentUser,
    get_current_user,
    get_db,
    require_platform_admin,
    require_tenant_role,
)
from app.schemas import (
    AuditEvent,
    AuditEventPage,
    Member,
    MemberUpsert,
    Problem,
    Slug,
    Tenant,
    TenantCreate,
    TenantUpdate,
)

router = APIRouter(prefix="/tenants", tags=["tenants"])
_404: dict[int | str, dict[str, Any]] = {404: {"model": Problem}, 403: {"model": Problem}}


async def _get_tenant(db: AsyncSession, tenant_id: str, role: str | None) -> Tenant:
    row = (
        await db.execute(
            text("SELECT tenant_id, name, created_at FROM tenants WHERE tenant_id = :t"),
            {"t": tenant_id},
        )
    ).one()
    return Tenant(tenant_id=row.tenant_id, name=row.name, created_at=row.created_at, role=role)


@router.post(
    "",
    response_model=Tenant,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": Problem}, 422: {"model": Problem}},
)
async def create_tenant(
    body: TenantCreate,
    admin: CurrentUser = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> Tenant:
    try:
        await db.execute(
            text("INSERT INTO tenants (tenant_id, name) VALUES (:t, :n)"),
            {"t": body.tenant_id, "n": body.name},
        )
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "El tenant ya existe") from None
    if body.owner_user_id is not None:
        exists = (
            await db.execute(
                text("SELECT 1 FROM users WHERE user_id = :u"), {"u": body.owner_user_id}
            )
        ).scalar_one_or_none()
        if exists is None:
            await db.rollback()
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "owner_user_id no existe")
        await db.execute(
            text("INSERT INTO tenant_members (tenant_id, user_id, role) VALUES (:t, :u, 'owner')"),
            {"t": body.tenant_id, "u": body.owner_user_id},
        )
    await record_event(
        db,
        event_type="TENANT_CREATED",
        actor_id=admin.actor_id,
        tenant_id=body.tenant_id,
        details={"name": body.name, "owner_user_id": body.owner_user_id},
    )
    await db.commit()
    return await _get_tenant(db, body.tenant_id, "owner")


@router.get("", response_model=list[Tenant])
async def list_tenants(
    user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[Tenant]:
    rows = (
        await db.execute(
            text(
                """
                SELECT t.tenant_id, t.name, t.created_at,
                       CASE WHEN :admin THEN 'owner' ELSE m.role END AS role
                FROM tenants t
                LEFT JOIN tenant_members m ON m.tenant_id = t.tenant_id AND m.user_id = :u
                WHERE :admin OR m.user_id IS NOT NULL
                ORDER BY t.tenant_id
                """
            ),
            {"u": user.user_id, "admin": user.is_platform_admin},
        )
    ).all()
    return [
        Tenant(tenant_id=r.tenant_id, name=r.name, created_at=r.created_at, role=r.role)
        for r in rows
    ]


@router.get("/{tenant_id}", response_model=Tenant, responses=_404)
async def get_tenant(
    tenant_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Tenant:
    role = await require_tenant_role(db, tenant_id, user, "viewer")
    return await _get_tenant(db, tenant_id, role)


@router.patch("/{tenant_id}", response_model=Tenant, responses=_404)
async def update_tenant(
    tenant_id: Slug,
    body: TenantUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Tenant:
    role = await require_tenant_role(db, tenant_id, user, "owner")
    before = (
        await db.execute(
            text("SELECT name FROM tenants WHERE tenant_id = :t FOR UPDATE"), {"t": tenant_id}
        )
    ).scalar_one()
    if before != body.name:
        await db.execute(
            text("UPDATE tenants SET name = :n WHERE tenant_id = :t"),
            {"n": body.name, "t": tenant_id},
        )
        await record_event(
            db,
            event_type="TENANT_UPDATED",
            actor_id=user.actor_id,
            tenant_id=tenant_id,
            details={"changes": {"name": {"before": before, "after": body.name}}},
        )
        await db.commit()
    return await _get_tenant(db, tenant_id, role)


async def _members(db: AsyncSession, tenant_id: str) -> list[Member]:
    rows = (
        await db.execute(
            text(
                """
                SELECT m.tenant_id, m.user_id, u.email, m.role
                FROM tenant_members m JOIN users u USING (user_id)
                WHERE m.tenant_id = :t ORDER BY m.user_id
                """
            ),
            {"t": tenant_id},
        )
    ).all()
    return [
        Member(tenant_id=r.tenant_id, user_id=r.user_id, email=r.email, role=r.role) for r in rows
    ]


@router.get("/{tenant_id}/members", response_model=list[Member], responses=_404)
async def list_members(
    tenant_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Member]:
    await require_tenant_role(db, tenant_id, user, "viewer")
    return await _members(db, tenant_id)


async def _lock_and_count_owners(db: AsyncSession, tenant_id: str) -> int:
    # Bloquea el tenant para serializar cambios de pertenencia y no dejarlo sin owner.
    await db.execute(
        text("SELECT 1 FROM tenants WHERE tenant_id = :t FOR UPDATE"), {"t": tenant_id}
    )
    count: int = (
        await db.execute(
            text("SELECT count(*) FROM tenant_members WHERE tenant_id = :t AND role = 'owner'"),
            {"t": tenant_id},
        )
    ).scalar_one()
    return count


@router.put(
    "/{tenant_id}/members/{user_id}",
    response_model=Member,
    responses={**_404, 409: {"model": Problem}, 422: {"model": Problem}},
)
async def upsert_member(
    tenant_id: Slug,
    user_id: int,
    body: MemberUpsert,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Member:
    await require_tenant_role(db, tenant_id, user, "owner")
    owners = await _lock_and_count_owners(db, tenant_id)
    target = (
        await db.execute(text("SELECT email FROM users WHERE user_id = :u"), {"u": user_id})
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "El usuario no existe")
    previous = (
        await db.execute(
            text("SELECT role FROM tenant_members WHERE tenant_id = :t AND user_id = :u"),
            {"t": tenant_id, "u": user_id},
        )
    ).scalar_one_or_none()
    if previous == "owner" and body.role != "owner" and owners <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "El tenant debe conservar al menos un owner")
    if previous != body.role:
        await db.execute(
            text(
                """
                INSERT INTO tenant_members (tenant_id, user_id, role) VALUES (:t, :u, :r)
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET role = EXCLUDED.role
                """
            ),
            {"t": tenant_id, "u": user_id, "r": body.role},
        )
        await record_event(
            db,
            event_type="MEMBER_ADDED" if previous is None else "MEMBER_ROLE_CHANGED",
            actor_id=user.actor_id,
            tenant_id=tenant_id,
            severity="INFO" if previous is None else "WARNING",
            details={"user_id": user_id, "role": {"before": previous, "after": body.role}},
        )
        await db.commit()
    return Member(tenant_id=tenant_id, user_id=user_id, email=target, role=body.role)


@router.delete(
    "/{tenant_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_404, 409: {"model": Problem}},
)
async def remove_member(
    tenant_id: Slug,
    user_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await require_tenant_role(db, tenant_id, user, "owner")
    owners = await _lock_and_count_owners(db, tenant_id)
    previous = (
        await db.execute(
            text("SELECT role FROM tenant_members WHERE tenant_id = :t AND user_id = :u"),
            {"t": tenant_id, "u": user_id},
        )
    ).scalar_one_or_none()
    if previous is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No es miembro del tenant")
    if previous == "owner" and owners <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "El tenant debe conservar al menos un owner")
    await db.execute(
        text("DELETE FROM tenant_members WHERE tenant_id = :t AND user_id = :u"),
        {"t": tenant_id, "u": user_id},
    )
    await record_event(
        db,
        event_type="MEMBER_REMOVED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        severity="WARNING",
        details={"user_id": user_id, "role": previous},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _encode_cursor(event_id: int) -> str:
    return base64.urlsafe_b64encode(str(event_id).encode()).decode()


def _decode_cursor(cursor: str) -> int:
    try:
        return int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "cursor no válido") from None


@router.get("/{tenant_id}/admin-events", response_model=AuditEventPage, responses=_404)
async def list_admin_events(
    tenant_id: Slug,
    event_type: str | None = None,
    node_id: str | None = None,
    since: datetime | None = Query(default=None, alias="from"),
    until: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=100, ge=1, le=1000),
    cursor: str | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AuditEventPage:
    """Eventos administrativos del tenant (altas, cambios, bajas, credenciales), más
    recientes primero. Los eventos de ingesta se consultan en la API de consultas."""
    await require_tenant_role(db, tenant_id, user, "operator")
    params: dict[str, Any] = {"t": tenant_id, "lim": limit + 1}
    where = ["tenant_id = :t", "actor_type IN ('user', 'system')"]
    if event_type:
        where.append("event_type = :et")
        params["et"] = event_type
    if node_id:
        where.append("node_id = :n")
        params["n"] = node_id
    if since:
        where.append("occurred_at >= :since")
        params["since"] = since
    if until:
        where.append("occurred_at < :until")
        params["until"] = until
    if cursor:
        where.append("audit_event_id < :before")
        params["before"] = _decode_cursor(cursor)
    rows = (
        await db.execute(
            text(
                "SELECT audit_event_id, occurred_at, actor_type, actor_id, event_type, severity, "  # noqa: S608 (solo fragmentos constantes; valores parametrizados)
                "tenant_id, node_id, details FROM audit_events WHERE "
                + " AND ".join(where)
                + " ORDER BY audit_event_id DESC LIMIT :lim"
            ),
            params,
        )
    ).all()
    items = [AuditEvent.model_validate(r._mapping) for r in rows[:limit]]
    next_cursor = _encode_cursor(items[-1].audit_event_id) if len(rows) > limit else None
    return AuditEventPage(items=items, next_cursor=next_cursor)
