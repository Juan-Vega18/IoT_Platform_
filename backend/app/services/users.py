"""Lectura de usuarios con sus pertenencias."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas import Membership, User


async def load_user(db: AsyncSession, user_id: int) -> User | None:
    row = (
        await db.execute(
            text(
                """
                SELECT u.user_id, u.email, u.is_active, u.created_at,
                       (pa.user_id IS NOT NULL) AS is_platform_admin
                FROM users u LEFT JOIN platform_admins pa USING (user_id)
                WHERE u.user_id = :u
                """
            ),
            {"u": user_id},
        )
    ).one_or_none()
    if row is None:
        return None
    memberships = (
        await db.execute(
            text(
                """
                SELECT m.tenant_id, t.name, m.role
                FROM tenant_members m JOIN tenants t USING (tenant_id)
                WHERE m.user_id = :u ORDER BY m.tenant_id
                """
            ),
            {"u": user_id},
        )
    ).all()
    return User(
        user_id=row.user_id,
        email=row.email,
        is_active=row.is_active,
        is_platform_admin=row.is_platform_admin,
        created_at=row.created_at,
        memberships=[
            Membership(tenant_id=m.tenant_id, name=m.name, role=m.role) for m in memberships
        ],
    )
