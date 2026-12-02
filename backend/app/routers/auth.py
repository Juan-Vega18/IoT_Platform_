"""Login con JWT de acceso corto y refresh token opaco rotatorio.

- Contraseñas: argon2id (``app.core.security``).
- Acceso: JWT HS256 de ``access_token_ttl_s`` (15 min por defecto).
- Refresh: secreto opaco; en BD solo su SHA-256. Cada uso lo rota dentro de la misma
  familia. Presentar uno ya usado o revocado se trata como robo: se revoca la familia
  entera y se audita como CRITICAL.
- Cada login (bueno o malo), refresh rechazado, logout y cambio de contraseña queda en
  ``audit_events``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_event
from app.core.config import Settings
from app.core.deps import CurrentUser, client_meta, get_current_user, get_db, get_settings_dep
from app.core.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    new_opaque_secret,
    sha256,
    verify_password,
)
from app.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    LogoutRequest,
    Problem,
    RefreshRequest,
    Session,
    User,
)
from app.services.users import load_user

router = APIRouter(prefix="/auth", tags=["auth"])

_401: dict[int | str, dict[str, Any]] = {401: {"model": Problem}}


async def _issue_session(
    db: AsyncSession,
    settings: Settings,
    request: Request,
    user_id: int,
    family_id: uuid.UUID | None = None,
) -> tuple[Session, uuid.UUID]:
    access = create_access_token(settings, user_id)
    now = datetime.now(UTC)
    refresh = new_opaque_secret(32)
    token_id = uuid.uuid4()
    refresh_expires_at = now + timedelta(seconds=settings.refresh_token_ttl_s)
    meta = client_meta(request)
    await db.execute(
        text(
            """
            INSERT INTO auth_refresh_tokens
                (token_id, family_id, user_id, token_sha256, issued_at, expires_at,
                 client_ip, user_agent)
            VALUES (:tid, :fid, :uid, :sha, :iat, :exp, CAST(:ip AS inet), :ua)
            """
        ),
        {
            "tid": token_id,
            "fid": family_id or uuid.uuid4(),
            "uid": user_id,
            "sha": sha256(refresh),
            "iat": now,
            "exp": refresh_expires_at,
            "ip": meta["client_ip"],
            "ua": meta["user_agent"],
        },
    )
    user = await load_user(db, user_id)
    assert user is not None
    session = Session(
        access_token=access.token,
        expires_in=access.expires_in,
        expires_at=now + timedelta(seconds=access.expires_in),
        refresh_token=refresh,
        refresh_expires_at=refresh_expires_at,
        user=user,
    )
    return session, token_id


async def revoke_user_tokens(db: AsyncSession, user_id: int, reason: str) -> int:
    result = await db.execute(
        text(
            """
            UPDATE auth_refresh_tokens SET revoked_at = clock_timestamp(), revoke_reason = :r
            WHERE user_id = :u AND revoked_at IS NULL
            """
        ),
        {"u": user_id, "r": reason},
    )
    return int(getattr(result, "rowcount", 0) or 0)


@router.post("/login", response_model=Session, responses={**_401, 429: {"model": Problem}})
async def login(
    body: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Session:
    email = body.email.lower()
    meta = client_meta(request)
    failures = (
        await db.execute(
            text(
                """
                SELECT count(*) FROM audit_events
                WHERE event_type = 'LOGIN_FAILED' AND details->>'email' = :e
                  AND occurred_at > clock_timestamp() - make_interval(secs => :w)
                """
            ),
            {"e": email, "w": settings.login_failure_window_s},
        )
    ).scalar_one()
    if failures >= settings.login_max_failures:
        await record_event(
            db,
            event_type="LOGIN_THROTTLED",
            actor_type="system",
            actor_id="api",
            severity="WARNING",
            details={"email": email, **meta},
        )
        await db.commit()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Demasiados intentos fallidos; espera antes de reintentar",
            headers={"Retry-After": str(settings.login_failure_window_s)},
        )

    row = (
        await db.execute(
            text("SELECT user_id, password_hash, is_active FROM users WHERE email = :e"),
            {"e": email},
        )
    ).one_or_none()
    ok = verify_password(row.password_hash if row else None, body.password)
    if row is None or not ok or not row.is_active:
        reason = "UNKNOWN_EMAIL" if row is None else ("BAD_PASSWORD" if not ok else "INACTIVE")
        await record_event(
            db,
            event_type="LOGIN_FAILED",
            actor_type="system",
            actor_id="api",
            severity="WARNING",
            details={
                "email": email,
                "reason": reason,
                "user_id": row.user_id if row else None,
                **meta,
            },
        )
        await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email o contraseña incorrectos")

    if needs_rehash(row.password_hash):
        await db.execute(
            text("UPDATE users SET password_hash = :h WHERE user_id = :u"),
            {"h": hash_password(body.password), "u": row.user_id},
        )
    session, token_id = await _issue_session(db, settings, request, row.user_id)
    await record_event(
        db,
        event_type="LOGIN_SUCCEEDED",
        actor_id=str(row.user_id),
        details={"refresh_token_id": str(token_id), **meta},
    )
    await db.commit()
    return session


@router.post("/refresh", response_model=Session, responses=_401)
async def refresh(
    body: RefreshRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Session:
    row = (
        await db.execute(
            text(
                """
                SELECT t.token_id, t.family_id, t.user_id, t.expires_at, t.used_at,
                       t.revoked_at, u.is_active
                FROM auth_refresh_tokens t JOIN users u USING (user_id)
                WHERE t.token_sha256 = :sha
                FOR UPDATE OF t
                """
            ),
            {"sha": sha256(body.refresh_token)},
        )
    ).one_or_none()
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token no válido")
    if row is None:
        raise unauthorized
    meta = client_meta(request)
    if row.used_at is not None or row.revoked_at is not None:
        # Reutilización: alguien más tiene (o tuvo) este token. Se corta la familia.
        await db.execute(
            text(
                """
                UPDATE auth_refresh_tokens
                SET revoked_at = clock_timestamp(), revoke_reason = 'REUSE_DETECTED'
                WHERE family_id = :f AND revoked_at IS NULL
                """
            ),
            {"f": row.family_id},
        )
        await record_event(
            db,
            event_type="REFRESH_TOKEN_REUSE",
            actor_type="system",
            actor_id="api",
            severity="CRITICAL",
            details={
                "user_id": row.user_id,
                "family_id": str(row.family_id),
                "token_id": str(row.token_id),
                **meta,
            },
        )
        await db.commit()
        raise unauthorized
    if row.expires_at <= datetime.now(UTC) or not row.is_active:
        raise unauthorized

    session, new_id = await _issue_session(db, settings, request, row.user_id, row.family_id)
    await db.execute(
        text(
            """
            UPDATE auth_refresh_tokens SET used_at = clock_timestamp(), replaced_by = :n
            WHERE token_id = :t
            """
        ),
        {"n": new_id, "t": row.token_id},
    )
    await db.commit()
    return session


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, responses=_401)
async def logout(
    request: Request,
    body: LogoutRequest | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Con ``refresh_token`` cierra esa sesión (su familia); sin él, todas las del usuario."""
    details: dict[str, Any] = dict(client_meta(request))
    if body is not None and body.refresh_token:
        result = await db.execute(
            text(
                """
                UPDATE auth_refresh_tokens
                SET revoked_at = clock_timestamp(), revoke_reason = 'LOGOUT'
                WHERE revoked_at IS NULL AND user_id = :u AND family_id = (
                    SELECT family_id FROM auth_refresh_tokens WHERE token_sha256 = :sha)
                """
            ),
            {"u": user.user_id, "sha": sha256(body.refresh_token)},
        )
        details["scope"] = "session"
        details["revoked"] = getattr(result, "rowcount", 0)
    else:
        details["scope"] = "all"
        details["revoked"] = await revoke_user_tokens(db, user.user_id, "LOGOUT")
    await record_event(db, event_type="LOGOUT", actor_id=user.actor_id, details=details)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=User, responses=_401)
async def me(
    user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> User:
    loaded = await load_user(db, user.user_id)
    assert loaded is not None
    return loaded


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT, responses=_401)
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    current = (
        await db.execute(
            text("SELECT password_hash FROM users WHERE user_id = :u FOR UPDATE"),
            {"u": user.user_id},
        )
    ).scalar_one()
    if not verify_password(current, body.current_password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Contraseña actual incorrecta")
    await db.execute(
        text("UPDATE users SET password_hash = :h WHERE user_id = :u"),
        {"h": hash_password(body.new_password), "u": user.user_id},
    )
    revoked = await revoke_user_tokens(db, user.user_id, "PASSWORD_CHANGED")
    await record_event(
        db,
        event_type="PASSWORD_CHANGED",
        actor_id=user.actor_id,
        severity="WARNING",
        details={"revoked_refresh_tokens": revoked, **client_meta(request)},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
