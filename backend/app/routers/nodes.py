"""Registro de nodos y sus credenciales MQTT.

Identidad (ADR-003 §2, ADR-004): ``node_id`` es global, nunca se reutiliza ni cambia de
tenant o de tipo de dispositivo; la baja es lógica y definitiva. Lo garantizan también
los triggers de la migración ``api_0001``. La API solo LEE la evidencia (raw_messages,
observations, node_state, audit_events de ingesta) para calcular la salud del nodo.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import diff, record_event
from app.core.config import Settings
from app.core.deps import (
    CurrentUser,
    get_current_user,
    get_db,
    get_settings_dep,
    require_tenant_role,
)
from app.core.security import hash_password, new_opaque_secret
from app.schemas import (
    CredentialRevoke,
    MqttCredentialInfo,
    MqttSecret,
    Node,
    NodeCreate,
    NodeCreated,
    NodeHealth,
    NodeRetire,
    NodeState,
    NodeUpdate,
    Problem,
    Slug,
)

router = APIRouter(tags=["nodes"])
_ERR: dict[int | str, dict[str, Any]] = {404: {"model": Problem}, 403: {"model": Problem}}

# Periodo supuesto para clasificar la salud cuando el nodo no declara sampling.period_ms.
DEFAULT_PERIOD_MS = 60_000

_NODE_SQL = """
SELECT n.node_id, n.tenant_id, n.alias, n.device_type_id, n.device_type_version,
       n.initial_boot_counter, n.status, n.created_at, n.retired_at,
       s.last_seen_at, s.last_boot_counter, s.last_sample_sequence, s.last_observation_id,
       lo.time_quality AS time_quality_last,
       lr.period_ms, lr.firmware,
       COALESCE(r24.accepted, 0) AS received_24h,
       COALESCE(r24.duplicated, 0) AS duplicates_24h,
       COALESCE(r24.out_of_order, 0) AS out_of_order_24h,
       COALESCE(r24.rejected, 0) AS rejected_24h,
       (SELECT count(*) FROM raw_messages rc
         WHERE rc.node_id = n.node_id AND rc.classification = 'IDENTITY_CONFLICT')
           AS conflicts_total,
       (SELECT count(*) FROM audit_events ae
         WHERE ae.node_id = n.node_id AND ae.event_type = 'BOOT_REGRESSION')
           AS boot_regressions_total,
       (SELECT COALESCE(sum(ms.missing_count), 0) FROM missing_sequences ms
         WHERE ms.node_id = n.node_id) AS missing_now
FROM nodes n
LEFT JOIN node_state s ON s.node_id = n.node_id
LEFT JOIN observations lo ON lo.observation_id = s.last_observation_id
LEFT JOIN LATERAL (
    SELECT (j #>> '{sampling,period_ms}')::bigint AS period_ms,
           j #>> '{node,firmware}' AS firmware
    FROM raw_messages r,
         LATERAL (SELECT convert_from(r.payload, 'UTF8')::jsonb AS j) p
    WHERE r.raw_message_id = lo.first_raw_message_id
) lr ON true
LEFT JOIN LATERAL (
    SELECT count(*) FILTER (WHERE validation_status = 'ACCEPTED') AS accepted,
           count(*) FILTER (WHERE classification = 'DUPLICATED') AS duplicated,
           count(*) FILTER (WHERE classification = 'OUT_OF_ORDER') AS out_of_order,
           count(*) FILTER (WHERE validation_status = 'REJECTED') AS rejected
    FROM raw_messages r
    WHERE r.node_id = n.node_id
      AND r.server_received_at > clock_timestamp() - interval '24 hours'
) r24 ON true
"""

_CRED_SQL = """
SELECT credential_id, node_id, mqtt_username, mqtt_client_id, publish_topics,
       subscribe_topics, issued_at, issued_by, revoked_at, revoke_reason
FROM node_mqtt_credentials
"""


def topics_for(tenant_id: str, node_id: str) -> tuple[list[str], list[str]]:
    """ACL del nodo según ADR-003 §2: publica solo en sus topics, escucha solo los suyos."""
    base = f"iot/v1/{tenant_id}/{node_id}"
    return [f"{base}/telemetry", f"{base}/status"], [f"{base}/ack", f"{base}/config"]


def _health(row: Any) -> NodeHealth:
    period = int(row.period_ms) if row.period_ms else None
    if row.status == "retired":
        state = "retired"
    elif row.last_seen_at is None:
        state = "never"
    else:
        age_ms = (datetime.now(UTC) - row.last_seen_at).total_seconds() * 1000
        p = period or DEFAULT_PERIOD_MS
        state = "receiving" if age_ms <= 3 * p else ("late" if age_ms <= 30 * p else "silent")
    return NodeHealth(
        status=state,
        expected_period_ms=period,
        received_24h=row.received_24h,
        missing_now=row.missing_now,
        duplicates_24h=row.duplicates_24h,
        out_of_order_24h=row.out_of_order_24h,
        conflicts_total=row.conflicts_total,
        rejected_24h=row.rejected_24h,
        boot_regressions_total=row.boot_regressions_total,
        time_quality_last=row.time_quality_last,
    )


def _cred(row: Any) -> MqttCredentialInfo:
    return MqttCredentialInfo(
        credential_id=row.credential_id,
        mqtt_username=row.mqtt_username,
        mqtt_client_id=row.mqtt_client_id,
        publish_topics=list(row.publish_topics),
        subscribe_topics=list(row.subscribe_topics),
        issued_at=row.issued_at,
        issued_by=row.issued_by,
        revoked_at=row.revoked_at,
        revoke_reason=row.revoke_reason,
    )


def _node(row: Any, cred: MqttCredentialInfo | None) -> Node:
    state = None
    if row.last_seen_at is not None:
        state = NodeState(
            last_seen_at=row.last_seen_at,
            last_boot_counter=row.last_boot_counter,
            last_sample_sequence=row.last_sample_sequence,
            last_observation_id=row.last_observation_id,
            firmware=row.firmware,
        )
    return Node(
        node_id=row.node_id,
        tenant_id=row.tenant_id,
        alias=row.alias,
        device_type_id=row.device_type_id,
        device_type_version=row.device_type_version,
        initial_boot_counter=row.initial_boot_counter,
        status=row.status,
        created_at=row.created_at,
        retired_at=row.retired_at,
        topic=f"iot/v1/{row.tenant_id}/{row.node_id}/telemetry",
        state=state,
        health=_health(row),
        mqtt_credential=cred,
    )


async def _active_creds(db: AsyncSession, node_ids: list[str]) -> dict[str, MqttCredentialInfo]:
    if not node_ids:
        return {}
    rows = (
        await db.execute(
            text(_CRED_SQL + " WHERE node_id = ANY(:ids) AND revoked_at IS NULL"),
            {"ids": node_ids},
        )
    ).all()
    return {r.node_id: _cred(r) for r in rows}


async def load_node(db: AsyncSession, node_id: str) -> Node | None:
    row = (
        await db.execute(text(_NODE_SQL + " WHERE n.node_id = :n"), {"n": node_id})
    ).one_or_none()
    if row is None:
        return None
    creds = await _active_creds(db, [node_id])
    return _node(row, creds.get(node_id))


async def _authorize_node(
    db: AsyncSession, node_id: str, user: CurrentUser, min_role: str, *, lock: bool = False
) -> Any:
    """Devuelve la fila del nodo o 404 (también si el usuario no es del tenant)."""
    row = (
        await db.execute(
            text(
                "SELECT node_id, tenant_id, status, alias, device_type_id, device_type_version "
                "FROM nodes WHERE node_id = :n" + (" FOR UPDATE" if lock else "")
            ),
            {"n": node_id},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nodo no encontrado")
    try:
        await require_tenant_role(db, row.tenant_id, user, min_role)  # type: ignore[arg-type]
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Nodo no encontrado") from None
        raise
    return row


async def _issue_credential(
    db: AsyncSession,
    settings: Settings,
    *,
    tenant_id: str,
    node_id: str,
    user: CurrentUser,
) -> MqttSecret:
    """Revoca la credencial activa (si hay) y emite otra. El secreto no se guarda."""
    previous = (
        await db.execute(
            text(
                "UPDATE node_mqtt_credentials SET revoked_at = clock_timestamp(), "
                "revoked_by = :u, revoke_reason = 'ROTATED' "
                "WHERE node_id = :n AND revoked_at IS NULL RETURNING credential_id"
            ),
            {"n": node_id, "u": user.user_id},
        )
    ).scalar_one_or_none()
    password = new_opaque_secret(32)
    publish, subscribe = topics_for(tenant_id, node_id)
    credential_id = (
        await db.execute(
            text(
                """
                INSERT INTO node_mqtt_credentials
                    (node_id, mqtt_username, mqtt_client_id, password_hash,
                     publish_topics, subscribe_topics, issued_by)
                VALUES (:n, :n, :n, :h, :pub, :sub, :u)
                RETURNING credential_id
                """
            ),
            {
                "n": node_id,
                "h": hash_password(password),
                "pub": publish,
                "sub": subscribe,
                "u": user.user_id,
            },
        )
    ).scalar_one()
    await record_event(
        db,
        event_type="MQTT_CREDENTIAL_ISSUED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        node_id=node_id,
        severity="INFO" if previous is None else "WARNING",
        details={
            "credential_id": credential_id,
            "rotated_credential_id": previous,
            "publish_topics": publish,
            "subscribe_topics": subscribe,
        },
    )
    return MqttSecret(
        credential_id=credential_id,
        client_id=node_id,
        username=node_id,
        password=password,
        host=settings.mqtt_broker_host,
        port=settings.mqtt_broker_port,
        tls=settings.mqtt_broker_tls,
        topic=publish[0],
        publish_topics=publish,
        subscribe_topics=subscribe,
    )


@router.get("/tenants/{tenant_id}/nodes", response_model=list[Node], responses=_ERR)
async def list_nodes(
    tenant_id: Slug,
    node_status: str = Query(default="active", alias="status", pattern="^(active|retired|all)$"),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Node]:
    await require_tenant_role(db, tenant_id, user, "viewer")
    where = " WHERE n.tenant_id = :t" + ("" if node_status == "all" else " AND n.status = :s")
    rows = (
        await db.execute(
            text(_NODE_SQL + where + " ORDER BY n.node_id"), {"t": tenant_id, "s": node_status}
        )
    ).all()
    creds = await _active_creds(db, [r.node_id for r in rows])
    return [_node(r, creds.get(r.node_id)) for r in rows]


@router.post(
    "/tenants/{tenant_id}/nodes",
    response_model=NodeCreated,
    status_code=status.HTTP_201_CREATED,
    responses={**_ERR, 409: {"model": Problem}, 422: {"model": Problem}},
)
async def create_node(
    tenant_id: Slug,
    body: NodeCreate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> NodeCreated:
    """Registra un nodo y le emite su credencial MQTT (la contraseña se muestra una vez)."""
    await require_tenant_role(db, tenant_id, user, "operator")
    dt = (
        await db.execute(
            text("SELECT 1 FROM device_types WHERE device_type_id = :d AND version = :v"),
            {"d": body.device_type_id, "v": body.device_type_version},
        )
    ).scalar_one_or_none()
    if dt is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"No existe el tipo {body.device_type_id} v{body.device_type_version}",
        )
    try:
        await db.execute(
            text(
                """
                INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version,
                                   alias, initial_boot_counter)
                VALUES (:n, :t, :d, :v, :a, :b)
                """
            ),
            {
                "n": body.node_id,
                "t": tenant_id,
                "d": body.device_type_id,
                "v": body.device_type_version,
                "a": body.alias,
                "b": body.initial_boot_counter,
            },
        )
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"node_id {body.node_id} ya está registrado; un node_id no se reutiliza nunca",
        ) from None
    await record_event(
        db,
        event_type="NODE_REGISTERED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        node_id=body.node_id,
        details=body.model_dump(),
    )
    secret = await _issue_credential(
        db, settings, tenant_id=tenant_id, node_id=body.node_id, user=user
    )
    await db.commit()
    node = await load_node(db, body.node_id)
    assert node is not None
    return NodeCreated(node=node, mqtt=secret)


@router.get("/nodes/{node_id}", response_model=Node, responses=_ERR)
async def get_node(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Node:
    await _authorize_node(db, node_id, user, "viewer")
    node = await load_node(db, node_id)
    assert node is not None
    return node


@router.patch(
    "/nodes/{node_id}",
    response_model=Node,
    responses={**_ERR, 409: {"model": Problem}, 422: {"model": Problem}},
)
async def update_node(
    node_id: Slug,
    body: NodeUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Node:
    """Solo cambian el alias y la versión del tipo (mismo tipo; ADR-003 §7). Queda auditado."""
    row = await _authorize_node(db, node_id, user, "operator", lock=True)
    if row.status == "retired":
        raise HTTPException(status.HTTP_409_CONFLICT, "Un nodo dado de baja no se modifica")
    fields = body.model_dump(exclude_unset=True)
    if "device_type_version" in fields and fields["device_type_version"] is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "device_type_version no puede ser null"
        )
    before = {"alias": row.alias, "device_type_version": row.device_type_version}
    after = {**before, **fields}
    changes = diff(before, after)
    if not changes:
        node = await load_node(db, node_id)
        assert node is not None
        return node
    if "device_type_version" in changes:
        exists = (
            await db.execute(
                text("SELECT 1 FROM device_types WHERE device_type_id = :d AND version = :v"),
                {"d": row.device_type_id, "v": after["device_type_version"]},
            )
        ).scalar_one_or_none()
        if exists is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"No existe {row.device_type_id} v{after['device_type_version']}",
            )
    await db.execute(
        text("UPDATE nodes SET alias = :a, device_type_version = :v WHERE node_id = :n"),
        {"a": after["alias"], "v": after["device_type_version"], "n": node_id},
    )
    await record_event(
        db,
        event_type="NODE_UPDATED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        node_id=node_id,
        severity="WARNING" if "device_type_version" in changes else "INFO",
        details={"changes": changes},
    )
    await db.commit()
    node = await load_node(db, node_id)
    assert node is not None
    return node


@router.post(
    "/nodes/{node_id}/retire", response_model=Node, responses={**_ERR, 409: {"model": Problem}}
)
async def retire_node(
    node_id: Slug,
    body: NodeRetire,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Node:
    """Baja lógica y definitiva. La evidencia se conserva; el worker rechazará sus mensajes
    nuevos con NODE_RETIRED y su credencial MQTT queda revocada."""
    row = await _authorize_node(db, node_id, user, "owner", lock=True)
    if row.status == "retired":
        raise HTTPException(status.HTTP_409_CONFLICT, "El nodo ya está dado de baja")
    await db.execute(text("UPDATE nodes SET status = 'retired' WHERE node_id = :n"), {"n": node_id})
    revoked = (
        (
            await db.execute(
                text(
                    "UPDATE node_mqtt_credentials SET revoked_at = clock_timestamp(), "
                    "revoked_by = :u, revoke_reason = 'NODE_RETIRED' "
                    "WHERE node_id = :n AND revoked_at IS NULL RETURNING credential_id"
                ),
                {"n": node_id, "u": user.user_id},
            )
        )
        .scalars()
        .all()
    )
    await record_event(
        db,
        event_type="NODE_RETIRED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        node_id=node_id,
        severity="WARNING",
        details={"reason": body.reason, "revoked_credentials": list(revoked)},
    )
    await db.commit()
    node = await load_node(db, node_id)
    assert node is not None
    return node


@router.get(
    "/nodes/{node_id}/mqtt-credentials", response_model=list[MqttCredentialInfo], responses=_ERR
)
async def list_credentials(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[MqttCredentialInfo]:
    """Historial de credenciales del nodo (sin secretos)."""
    await _authorize_node(db, node_id, user, "operator")
    rows = (
        await db.execute(
            text(_CRED_SQL + " WHERE node_id = :n ORDER BY credential_id DESC"), {"n": node_id}
        )
    ).all()
    return [_cred(r) for r in rows]


@router.post(
    "/nodes/{node_id}/mqtt-credentials",
    response_model=MqttSecret,
    status_code=status.HTTP_201_CREATED,
    responses={**_ERR, 409: {"model": Problem}},
)
async def rotate_credential(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> MqttSecret:
    """Emite una credencial nueva y revoca la anterior (rotación)."""
    row = await _authorize_node(db, node_id, user, "operator", lock=True)
    if row.status == "retired":
        raise HTTPException(status.HTTP_409_CONFLICT, "Un nodo dado de baja no recibe credenciales")
    secret = await _issue_credential(
        db, settings, tenant_id=row.tenant_id, node_id=node_id, user=user
    )
    await db.commit()
    return secret


@router.post(
    "/nodes/{node_id}/mqtt-credentials/{credential_id}/revoke",
    response_model=MqttCredentialInfo,
    responses={**_ERR, 409: {"model": Problem}},
)
async def revoke_credential(
    node_id: Slug,
    credential_id: int,
    body: CredentialRevoke | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MqttCredentialInfo:
    row = await _authorize_node(db, node_id, user, "operator", lock=True)
    updated = (
        await db.execute(
            text(
                "UPDATE node_mqtt_credentials SET revoked_at = clock_timestamp(), "
                "revoked_by = :u, revoke_reason = 'REVOKED' "
                "WHERE node_id = :n AND credential_id = :c AND revoked_at IS NULL "
                "RETURNING credential_id"
            ),
            {"n": node_id, "c": credential_id, "u": user.user_id},
        )
    ).scalar_one_or_none()
    if updated is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "La credencial no existe para este nodo o ya está revocada"
        )
    await record_event(
        db,
        event_type="MQTT_CREDENTIAL_REVOKED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        node_id=node_id,
        severity="WARNING",
        details={"credential_id": credential_id, "reason": body.reason if body else None},
    )
    await db.commit()
    cred = (
        await db.execute(text(_CRED_SQL + " WHERE credential_id = :c"), {"c": credential_id})
    ).one()
    return _cred(cred)
