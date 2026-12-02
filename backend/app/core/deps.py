"""Dependencias compartidas de FastAPI: sesión de BD, usuario actual y control por tenant.

Las usan también otros paquetes de la API (por ejemplo ``app.queries``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import decode_access_token

Role = Literal["viewer", "operator", "owner"]
ROLE_RANK: dict[str, int] = {"viewer": 1, "operator": 2, "owner": 3}

_bearer = HTTPBearer(auto_error=False, description="JWT de acceso emitido por /api/v1/auth/login")


@dataclass(frozen=True, slots=True)
class CurrentUser:
    user_id: int
    email: str
    is_platform_admin: bool

    @property
    def actor_id(self) -> str:
        return str(self.user_id)


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Sesión por petición. Lo que no se confirme con ``commit()`` se revierte al cerrar."""
    async with request.app.state.sessionmaker() as session:
        yield session


def _unauthorized(detail: str = "Credenciales no válidas") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings_dep),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Falta el token de acceso")
    try:
        claims = decode_access_token(settings, credentials.credentials)
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise _unauthorized() from None
    # Se consulta en cada petición: desactivar a un usuario tiene efecto inmediato.
    row = (
        await db.execute(
            text(
                """
                SELECT u.user_id, u.email, u.is_active,
                       (pa.user_id IS NOT NULL) AS is_platform_admin
                FROM users u LEFT JOIN platform_admins pa USING (user_id)
                WHERE u.user_id = :uid
                """
            ),
            {"uid": user_id},
        )
    ).one_or_none()
    if row is None or not row.is_active:
        raise _unauthorized()
    return CurrentUser(
        user_id=row.user_id, email=row.email, is_platform_admin=row.is_platform_admin
    )


def require_platform_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Requiere administrador de plataforma")
    return user


async def tenant_role(db: AsyncSession, tenant_id: str, user: CurrentUser) -> str | None:
    """Rol efectivo del usuario en el tenant (un administrador de plataforma cuenta como owner)."""
    exists = (
        await db.execute(text("SELECT 1 FROM tenants WHERE tenant_id = :t"), {"t": tenant_id})
    ).scalar_one_or_none()
    if exists is None:
        return None
    if user.is_platform_admin:
        return "owner"
    role: str | None = (
        await db.execute(
            text("SELECT role FROM tenant_members WHERE tenant_id = :t AND user_id = :u"),
            {"t": tenant_id, "u": user.user_id},
        )
    ).scalar_one_or_none()
    return role


async def require_tenant_role(
    db: AsyncSession, tenant_id: str, user: CurrentUser, min_role: Role = "viewer"
) -> str:
    """404 si el tenant no existe o el usuario no es miembro (no se filtra su existencia);
    403 si es miembro con un rol insuficiente."""
    role = await tenant_role(db, tenant_id, user)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant no encontrado")
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requiere rol {min_role} en el tenant")
    return role


def client_meta(request: Request) -> dict[str, str | None]:
    """IP y user-agent para auditoría. Nunca cabeceras con credenciales."""
    return {
        "client_ip": request.client.host if request.client else None,
        "user_agent": (request.headers.get("user-agent") or "")[:300] or None,
    }
