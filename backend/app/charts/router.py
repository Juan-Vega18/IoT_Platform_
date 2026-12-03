"""Gráficas y tableros guardados (tablas ``saved_charts`` y ``dashboards``, api_0002).

Permisos:

- Ver: miembro del tenant (rol >= viewer) y la gráfica es ``tenant`` o la creó él.
  Las privadas de otros no se ven ni siquiera como administrador (404).
- Crear: cualquier miembro del tenant. Son vistas, no evidencia.
- Editar o archivar: quien la creó; si es ``tenant``, también el owner del tenant o un
  administrador de plataforma.
- Una gráfica solo puede referirse a nodos de su propio tenant (422 si no).

Cada cambio escribe un evento en ``audit_events`` en la misma transacción. Las
ediciones llevan la ``revision`` leída: si otro la cambió antes, 409 (sin pisar).
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_event
from app.core.deps import (
    ROLE_RANK,
    CurrentUser,
    get_current_user,
    get_db,
    require_tenant_role,
    tenant_role,
)

from .schemas import (
    SPEC_VERSION,
    ArchiveIn,
    Chart,
    ChartIn,
    ChartSpec,
    ChartUpdate,
    Dashboard,
    DashboardIn,
    DashboardItem,
    DashboardUpdate,
)

router = APIRouter(tags=["gráficas"])

_CHART_SELECT = """
    SELECT c.chart_id, c.tenant_id, c.name, c.description, c.visibility, c.spec_version,
           c.spec, c.revision, c.created_by, u.email AS created_by_email, c.created_at,
           c.updated_at, c.archived_at
    FROM saved_charts c JOIN users u ON u.user_id = c.created_by
"""
_DASH_SELECT = """
    SELECT d.dashboard_id, d.tenant_id, d.name, d.description, d.visibility, d.layout,
           d.revision, d.created_by, u.email AS created_by_email, d.created_at, d.updated_at,
           d.archived_at
    FROM dashboards d JOIN users u ON u.user_id = d.created_by
"""


def _can_see(row: Any, user: CurrentUser) -> bool:
    return bool(row.visibility == "tenant" or row.created_by == user.user_id)


def _can_edit(row: Any, user: CurrentUser, role: str | None) -> bool:
    if row.created_by == user.user_id:
        return True
    return row.visibility == "tenant" and role is not None and ROLE_RANK[role] >= ROLE_RANK["owner"]


def _chart(row: Any, user: CurrentUser, role: str | None) -> Chart:
    return Chart(
        chart_id=row.chart_id,
        tenant_id=row.tenant_id,
        name=row.name,
        description=row.description,
        visibility=row.visibility,
        spec_version=row.spec_version,
        spec=ChartSpec.model_validate(row.spec),
        revision=row.revision,
        created_by=row.created_by,
        created_by_email=row.created_by_email,
        created_at=row.created_at,
        updated_at=row.updated_at,
        can_edit=_can_edit(row, user, role),
    )


async def _check_nodes(db: AsyncSession, tenant_id: str, spec: ChartSpec) -> None:
    wanted = sorted({s.node_id for s in spec.series})
    found = {
        r[0]
        for r in await db.execute(
            text("SELECT node_id FROM nodes WHERE tenant_id = :t AND node_id = ANY(:n)"),
            {"t": tenant_id, "n": wanted},
        )
    }
    missing = [n for n in wanted if n not in found]
    if missing:
        raise HTTPException(
            422,
            detail=f"Nodos que no son de este tenant o no existen: {', '.join(missing)}",
        )


def _spec_json(spec: ChartSpec) -> str:
    return json.dumps(spec.model_dump(mode="json", by_alias=True), ensure_ascii=False)


# --------------------------------------------------------------------------- gráficas


@router.get("/tenants/{tenant_id}/charts", response_model=list[Chart])
async def list_charts(
    tenant_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Chart]:
    """Gráficas del tenant visibles para el usuario (compartidas y propias), recientes primero."""
    role = await require_tenant_role(db, tenant_id, user, "viewer")
    rows = (
        await db.execute(
            text(
                _CHART_SELECT + " WHERE c.tenant_id = :t AND c.archived_at IS NULL"
                " AND (c.visibility = 'tenant' OR c.created_by = :u)"
                " ORDER BY c.updated_at DESC LIMIT 500"
            ),
            {"t": tenant_id, "u": user.user_id},
        )
    ).all()
    return [_chart(r, user, role) for r in rows]


@router.post(
    "/tenants/{tenant_id}/charts", response_model=Chart, status_code=status.HTTP_201_CREATED
)
async def create_chart(
    tenant_id: str,
    body: ChartIn,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Chart:
    role = await require_tenant_role(db, tenant_id, user, "viewer")
    await _check_nodes(db, tenant_id, body.spec)
    chart_id = uuid.uuid4()
    await db.execute(
        text(
            """
            INSERT INTO saved_charts (chart_id, tenant_id, created_by, updated_by, name,
                                      description, visibility, spec_version, spec)
            VALUES (:id, :t, :u, :u, :name, :descr, :vis, :sv, CAST(:spec AS jsonb))
            """
        ),
        {
            "id": chart_id,
            "t": tenant_id,
            "u": user.user_id,
            "name": body.name.strip(),
            "descr": body.description,
            "vis": body.visibility,
            "sv": SPEC_VERSION,
            "spec": _spec_json(body.spec),
        },
    )
    await record_event(
        db,
        event_type="CHART_CREATED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        details={"chart_id": str(chart_id), "name": body.name, "visibility": body.visibility},
    )
    await db.commit()
    return await _load_chart(db, chart_id, user, role)


async def _load_chart(
    db: AsyncSession, chart_id: UUID, user: CurrentUser, role: str | None = None
) -> Chart:
    row = await _chart_row(db, chart_id, user)
    if role is None:
        role = await tenant_role(db, row.tenant_id, user)
    return _chart(row, user, role)


async def _chart_row(db: AsyncSession, chart_id: UUID, user: CurrentUser) -> Any:
    row = (
        await db.execute(text(_CHART_SELECT + " WHERE c.chart_id = :id"), {"id": chart_id})
    ).one_or_none()
    if row is None or row.archived_at is not None or not _can_see(row, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Gráfica no encontrada")
    if await tenant_role(db, row.tenant_id, user) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Gráfica no encontrada")
    return row


@router.get("/charts/{chart_id}", response_model=Chart)
async def get_chart(
    chart_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Chart:
    return await _load_chart(db, chart_id, user)


async def _editable(db: AsyncSession, chart_row: Any, user: CurrentUser, revision: int) -> str:
    role = await tenant_role(db, chart_row.tenant_id, user)
    if not _can_edit(chart_row, user, role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo quien la creó (o el owner) la edita")
    if chart_row.revision != revision:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Otra persona la cambió (revisión {chart_row.revision}); recarga antes "
            "de guardar",
        )
    assert role is not None
    return role


@router.put("/charts/{chart_id}", response_model=Chart)
async def update_chart(
    chart_id: UUID,
    body: ChartUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Chart:
    row = await _chart_row(db, chart_id, user)
    role = await _editable(db, row, user, body.revision)
    await _check_nodes(db, row.tenant_id, body.spec)
    res = await db.execute(
        text(
            """
            UPDATE saved_charts SET name = :name, description = :descr, visibility = :vis,
                   spec_version = :sv, spec = CAST(:spec AS jsonb), revision = revision + 1,
                   updated_by = :u
            WHERE chart_id = :id AND revision = :rev
            """
        ),
        {
            "id": chart_id,
            "rev": body.revision,
            "u": user.user_id,
            "name": body.name.strip(),
            "descr": body.description,
            "vis": body.visibility,
            "sv": SPEC_VERSION,
            "spec": _spec_json(body.spec),
        },
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        raise HTTPException(status.HTTP_409_CONFLICT, "Otra persona la cambió; recarga")
    await record_event(
        db,
        event_type="CHART_UPDATED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        details={"chart_id": str(chart_id), "revision": body.revision + 1},
    )
    await db.commit()
    return await _load_chart(db, chart_id, user, role)


@router.post("/charts/{chart_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
async def archive_chart(
    chart_id: UUID,
    body: ArchiveIn,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Archiva la gráfica (no se borra). Desaparece de listados y tableros."""
    row = await _chart_row(db, chart_id, user)
    await _editable(db, row, user, body.revision)
    await db.execute(
        text(
            "UPDATE saved_charts SET archived_at = clock_timestamp(), archived_by = :u, "
            "updated_by = :u, revision = revision + 1 WHERE chart_id = :id AND revision = :rev"
        ),
        {"id": chart_id, "u": user.user_id, "rev": body.revision},
    )
    await record_event(
        db,
        event_type="CHART_ARCHIVED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        details={"chart_id": str(chart_id)},
    )
    await db.commit()


# --------------------------------------------------------------------------- tableros


async def _dashboard_out(
    db: AsyncSession, row: Any, user: CurrentUser, role: str | None, with_charts: bool
) -> Dashboard:
    layout = [DashboardItem.model_validate(i) for i in row.layout]
    charts: list[Chart] = []
    hidden = 0
    if with_charts and layout:
        ids = [i.chart_id for i in layout]
        rows = {
            r.chart_id: r
            for r in (
                await db.execute(
                    text(_CHART_SELECT + " WHERE c.chart_id = ANY(:ids)"), {"ids": ids}
                )
            ).all()
        }
        for cid in dict.fromkeys(ids):
            r = rows.get(cid)
            if (
                r is None
                or r.archived_at is not None
                or r.tenant_id != row.tenant_id
                or not _can_see(r, user)
            ):
                hidden += 1
                continue
            charts.append(_chart(r, user, role))
    return Dashboard(
        dashboard_id=row.dashboard_id,
        tenant_id=row.tenant_id,
        name=row.name,
        description=row.description,
        visibility=row.visibility,
        layout=layout,
        revision=row.revision,
        created_by=row.created_by,
        created_by_email=row.created_by_email,
        created_at=row.created_at,
        updated_at=row.updated_at,
        can_edit=_can_edit(row, user, role),
        charts=charts,
        hidden_charts=hidden,
    )


async def _check_layout(db: AsyncSession, tenant_id: str, body: DashboardIn) -> None:
    ids = sorted({str(i.chart_id) for i in body.layout})
    if not ids:
        return
    found = {
        str(r[0])
        for r in await db.execute(
            text(
                "SELECT chart_id FROM saved_charts WHERE tenant_id = :t "
                "AND chart_id = ANY(CAST(:ids AS uuid[])) AND archived_at IS NULL"
            ),
            {"t": tenant_id, "ids": ids},
        )
    }
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(
            422,
            detail=f"Gráficas que no existen en este tenant: {', '.join(missing)}",
        )


def _layout_json(body: DashboardIn) -> str:
    return json.dumps([i.model_dump(mode="json") for i in body.layout])


@router.get("/tenants/{tenant_id}/dashboards", response_model=list[Dashboard])
async def list_dashboards(
    tenant_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Dashboard]:
    role = await require_tenant_role(db, tenant_id, user, "viewer")
    rows = (
        await db.execute(
            text(
                _DASH_SELECT + " WHERE d.tenant_id = :t AND d.archived_at IS NULL"
                " AND (d.visibility = 'tenant' OR d.created_by = :u)"
                " ORDER BY d.updated_at DESC LIMIT 200"
            ),
            {"t": tenant_id, "u": user.user_id},
        )
    ).all()
    return [await _dashboard_out(db, r, user, role, with_charts=False) for r in rows]


@router.post(
    "/tenants/{tenant_id}/dashboards",
    response_model=Dashboard,
    status_code=status.HTTP_201_CREATED,
)
async def create_dashboard(
    tenant_id: str,
    body: DashboardIn,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dashboard:
    await require_tenant_role(db, tenant_id, user, "viewer")
    await _check_layout(db, tenant_id, body)
    dashboard_id = uuid.uuid4()
    await db.execute(
        text(
            """
            INSERT INTO dashboards (dashboard_id, tenant_id, created_by, updated_by, name,
                                    description, visibility, layout)
            VALUES (:id, :t, :u, :u, :name, :descr, :vis, CAST(:layout AS jsonb))
            """
        ),
        {
            "id": dashboard_id,
            "t": tenant_id,
            "u": user.user_id,
            "name": body.name.strip(),
            "descr": body.description,
            "vis": body.visibility,
            "layout": _layout_json(body),
        },
    )
    await record_event(
        db,
        event_type="DASHBOARD_CREATED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        details={"dashboard_id": str(dashboard_id), "name": body.name},
    )
    await db.commit()
    return await get_dashboard(dashboard_id, user, db)


async def _dash_row(db: AsyncSession, dashboard_id: UUID, user: CurrentUser) -> Any:
    row = (
        await db.execute(text(_DASH_SELECT + " WHERE d.dashboard_id = :id"), {"id": dashboard_id})
    ).one_or_none()
    if row is None or row.archived_at is not None or not _can_see(row, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tablero no encontrado")
    if await tenant_role(db, row.tenant_id, user) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tablero no encontrado")
    return row


@router.get("/dashboards/{dashboard_id}", response_model=Dashboard)
async def get_dashboard(
    dashboard_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dashboard:
    """El tablero con sus gráficas visibles para quien lo abre."""
    row = await _dash_row(db, dashboard_id, user)
    role = await tenant_role(db, row.tenant_id, user)
    return await _dashboard_out(db, row, user, role, with_charts=True)


@router.put("/dashboards/{dashboard_id}", response_model=Dashboard)
async def update_dashboard(
    dashboard_id: UUID,
    body: DashboardUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dashboard:
    row = await _dash_row(db, dashboard_id, user)
    await _editable(db, row, user, body.revision)
    await _check_layout(db, row.tenant_id, body)
    res = await db.execute(
        text(
            """
            UPDATE dashboards SET name = :name, description = :descr, visibility = :vis,
                   layout = CAST(:layout AS jsonb), revision = revision + 1, updated_by = :u
            WHERE dashboard_id = :id AND revision = :rev
            """
        ),
        {
            "id": dashboard_id,
            "rev": body.revision,
            "u": user.user_id,
            "name": body.name.strip(),
            "descr": body.description,
            "vis": body.visibility,
            "layout": _layout_json(body),
        },
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        raise HTTPException(status.HTTP_409_CONFLICT, "Otra persona lo cambió; recarga")
    await record_event(
        db,
        event_type="DASHBOARD_UPDATED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        details={"dashboard_id": str(dashboard_id), "revision": body.revision + 1},
    )
    await db.commit()
    return await get_dashboard(dashboard_id, user, db)


@router.post("/dashboards/{dashboard_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
async def archive_dashboard(
    dashboard_id: UUID,
    body: ArchiveIn,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    row = await _dash_row(db, dashboard_id, user)
    await _editable(db, row, user, body.revision)
    await db.execute(
        text(
            "UPDATE dashboards SET archived_at = clock_timestamp(), archived_by = :u, "
            "updated_by = :u, revision = revision + 1 "
            "WHERE dashboard_id = :id AND revision = :rev"
        ),
        {"id": dashboard_id, "u": user.user_id, "rev": body.revision},
    )
    await record_event(
        db,
        event_type="DASHBOARD_ARCHIVED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        details={"dashboard_id": str(dashboard_id)},
    )
    await db.commit()
