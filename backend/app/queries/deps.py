"""Dependencias de la API de consultas: identidad, sesión de BD de solo lectura y tenant.

La autenticación y la sesión de BD las construye el módulo de login y nodos
(``app.core.deps``). Si todavía no existe (por ejemplo, en una rama que no lo
incluye), se usan **stubs claramente marcados** que fallan cerrados con 503:
nunca devuelven datos sin autenticación.
"""

from __future__ import annotations

import importlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Tiempo máximo de una sentencia de consulta. Protege la BD de consultas desbocadas.
STATEMENT_TIMEOUT_MS = 30_000


async def _stub_current_user() -> Any:
    # STUB claramente marcado: app.core.deps no está disponible. Falla cerrado.
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Autenticación no configurada (stub de app.queries.deps)",
    )


async def _stub_db() -> AsyncIterator[AsyncSession]:
    # STUB claramente marcado: app.core.deps no está disponible. Falla cerrado.
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Base de datos no configurada (stub de app.queries.deps)",
    )
    yield


# Dependencias públicas. Los tests (y main.py, si hiciera falta) las sobrescriben con
# ``app.dependency_overrides[get_current_user] = ...``. Al ser los mismos objetos que
# los de app.core.deps, sobrescribir uno u otro es equivalente.
get_current_user: Callable[..., Any]
get_db: Callable[..., Any]
try:
    _core = importlib.import_module("app.core.deps")
    get_current_user = _core.get_current_user
    get_db = _core.get_db
    AUTH_STUB = False
except ModuleNotFoundError:  # pragma: no cover - solo cuando falta app.core
    get_current_user = _stub_current_user
    get_db = _stub_db
    AUTH_STUB = True


async def get_read_db(db: Annotated[AsyncSession, Depends(get_db)]) -> AsyncSession:
    """Sesión de BD en una transacción ``REPEATABLE READ, READ ONLY`` con límite de tiempo.

    Todas las sentencias de una petición (por ejemplo, las secciones del informe de
    integridad, o el recuento y las filas de una exportación) ven la misma instantánea.

    Si la sesión ya tiene una transacción abierta (la dependencia de autenticación
    comparte la sesión y consulta ``users`` antes), se cierra con ``ROLLBACK`` y se
    abre una nueva: las rutas de este paquete son GET de solo lectura y no hay nada
    pendiente que confirmar.
    """
    if db.in_transaction():
        await db.rollback()
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    await db.execute(text(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}"))
    # Consultas acotadas por índice: la compilación JIT costaba 300-450 ms por consulta
    # en el banco y no compensaba en ninguna (ver tests/queries/bench/RESULTADOS.md).
    await db.execute(text("SET LOCAL jit = off"))
    return db


ReadDB = Annotated[AsyncSession, Depends(get_read_db)]
User = Annotated[Any, Depends(get_current_user)]


@dataclass(frozen=True, slots=True)
class NodeScope:
    """Nodo al que el usuario tiene acceso de lectura (rol >= viewer en su tenant)."""

    node_id: str
    tenant_id: str
    device_type_id: str
    device_type_version: int
    status: str


_NODE_ACCESS_SQL = text(
    """
    SELECT n.node_id, n.tenant_id, n.device_type_id, n.device_type_version, n.status
    FROM nodes n
    WHERE n.node_id = :node_id
      AND (
            CAST(:is_admin AS boolean)
            OR EXISTS (
                SELECT 1
                FROM tenant_members m
                JOIN users u ON u.user_id = m.user_id
                WHERE m.tenant_id = n.tenant_id
                  AND m.user_id = :user_id
                  AND u.is_active
                  AND m.role IN ('viewer', 'operator', 'owner')
            )
      )
    """
)

_TENANT_ACCESS_SQL = text(
    """
    SELECT CAST(:is_admin AS boolean) OR EXISTS (
        SELECT 1
        FROM tenant_members m
        JOIN users u ON u.user_id = m.user_id
        WHERE m.tenant_id = :tenant_id
          AND m.user_id = :user_id
          AND u.is_active
          AND m.role IN ('viewer', 'operator', 'owner')
    )
    """
)


def _user_params(user: Any) -> dict[str, Any]:
    return {
        "user_id": int(getattr(user, "user_id", -1)),
        "is_admin": bool(getattr(user, "is_platform_admin", False)),
    }


async def get_node_scope(node_id: str, user: User, db: ReadDB) -> NodeScope:
    """Resuelve el nodo y comprueba el tenant. 404 si no existe **o** no es visible.

    Se responde 404 (no 403) para no revelar la existencia de nodos de otros tenants.
    """
    row = (await db.execute(_NODE_ACCESS_SQL, {"node_id": node_id, **_user_params(user)})).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nodo no encontrado")
    return NodeScope(*row)


async def user_can_read_tenant(db: AsyncSession, user: Any, tenant_id: str | None) -> bool:
    if tenant_id is None:
        return bool(getattr(user, "is_platform_admin", False))
    result = await db.execute(_TENANT_ACCESS_SQL, {"tenant_id": tenant_id, **_user_params(user)})
    return bool(result.scalar_one())


Node = Annotated[NodeScope, Depends(get_node_scope)]
