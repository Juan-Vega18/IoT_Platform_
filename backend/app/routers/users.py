"""Gestión de usuarios (administradores de plataforma). Los usuarios no se borran:
se desactivan, y desactivar revoca sus refresh tokens al instante."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import diff, record_event
from app.core.deps import CurrentUser, get_current_user, get_db, require_platform_admin
from app.core.security import hash_password
from app.routers.auth import revoke_user_tokens
from app.schemas import Problem, User, UserCreate, UserUpdate
from app.services.users import load_user

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "",
    response_model=User,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": Problem}},
)
async def create_user(
    body: UserCreate,
    admin: CurrentUser = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> User:
    email = body.email.lower()
    try:
        user_id = (
            await db.execute(
                text("INSERT INTO users (email, password_hash) VALUES (:e, :h) RETURNING user_id"),
                {"e": email, "h": hash_password(body.password)},
            )
        ).scalar_one()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Ya existe un usuario con ese email"
        ) from None
    if body.is_platform_admin:
        await db.execute(
            text("INSERT INTO platform_admins (user_id, granted_by) VALUES (:u, :g)"),
            {"u": user_id, "g": admin.user_id},
        )
    await record_event(
        db,
        event_type="USER_CREATED",
        actor_id=admin.actor_id,
        details={"user_id": user_id, "email": email, "is_platform_admin": body.is_platform_admin},
    )
    await db.commit()
    created = await load_user(db, user_id)
    assert created is not None
    return created


@router.get("", response_model=list[User])
async def list_users(
    _: CurrentUser = Depends(require_platform_admin), db: AsyncSession = Depends(get_db)
) -> list[User]:
    ids = (await db.execute(text("SELECT user_id FROM users ORDER BY user_id"))).scalars().all()
    return [u for uid in ids if (u := await load_user(db, uid)) is not None]


@router.get("/{user_id}", response_model=User, responses={404: {"model": Problem}})
async def get_user(
    user_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    if user.user_id != user_id and not user.is_platform_admin:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    found = await load_user(db, user_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    return found


@router.patch(
    "/{user_id}", response_model=User, responses={404: {"model": Problem}, 409: {"model": Problem}}
)
async def update_user(
    user_id: int,
    body: UserUpdate,
    admin: CurrentUser = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> User:
    before = await load_user(db, user_id)
    if before is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    if user_id == admin.user_id and (body.is_active is False or body.is_platform_admin is False):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Un administrador no puede desactivarse ni quitarse el rol a sí mismo",
        )
    await db.execute(text("SELECT 1 FROM users WHERE user_id = :u FOR UPDATE"), {"u": user_id})
    if body.is_active is not None and body.is_active != before.is_active:
        await db.execute(
            text("UPDATE users SET is_active = :a WHERE user_id = :u"),
            {"a": body.is_active, "u": user_id},
        )
        if not body.is_active:
            await revoke_user_tokens(db, user_id, "USER_DEACTIVATED")
    if body.is_platform_admin is True and not before.is_platform_admin:
        await db.execute(
            text("INSERT INTO platform_admins (user_id, granted_by) VALUES (:u, :g)"),
            {"u": user_id, "g": admin.user_id},
        )
    elif body.is_platform_admin is False and before.is_platform_admin:
        await db.execute(text("DELETE FROM platform_admins WHERE user_id = :u"), {"u": user_id})
    after = await load_user(db, user_id)
    assert after is not None
    changes = diff(
        {"is_active": before.is_active, "is_platform_admin": before.is_platform_admin},
        {"is_active": after.is_active, "is_platform_admin": after.is_platform_admin},
    )
    if changes:
        await record_event(
            db,
            event_type="USER_UPDATED",
            actor_id=admin.actor_id,
            severity="WARNING",
            details={"user_id": user_id, "changes": changes},
        )
    await db.commit()
    return after
