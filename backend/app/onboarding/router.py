"""Alta robusta de nodos: asistente, ficha versionada, fotos, kit de conexión,
validador del contrato y nodos simulados.

Todo cambio queda en ``audit_events`` en la misma transacción. ``node_id`` sigue siendo
inmutable y nunca se reutiliza (``api_0001``); la ficha es descriptiva y versionada.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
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
from app.onboarding import contract_check, kit, profiles, simulations
from app.onboarding.schemas import (
    BrokerInfo,
    ContractCheckIn,
    ContractCheckResult,
    DeviceTypeFields,
    NodeOnboard,
    NodeOnboarded,
    NodeProfile,
    NodeProfileIn,
    NodeProfileUpdate,
    OnboardingKit,
    Photo,
    SimConfig,
    Simulation,
    SimulationCreate,
    SimulationReport,
    SimulationUpdate,
)
from app.routers.nodes import _authorize_node, _issue_credential, load_node
from app.schemas import NodeCreate, Problem, Slug

router = APIRouter(tags=["onboarding"])
sim_router = APIRouter(tags=["simulations"])
_ERR: dict[int | str, dict[str, Any]] = {404: {"model": Problem}, 403: {"model": Problem}}
_WRITE_ERR: dict[int | str, dict[str, Any]] = {
    **_ERR,
    409: {"model": Problem},
    422: {"model": Problem},
}


async def _device_type_schema(
    db: AsyncSession, device_type_id: str, version: int
) -> dict[str, Any]:
    schema = (
        await db.execute(
            text("SELECT data_schema FROM device_types WHERE device_type_id = :d AND version = :v"),
            {"d": device_type_id, "v": version},
        )
    ).scalar_one_or_none()
    if schema is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"No existe el tipo {device_type_id} v{version}"
        )
    return dict(schema)


async def _insert_node(
    db: AsyncSession, tenant_id: str, body: NodeCreate, user: CurrentUser, via: str
) -> None:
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
        details={**body.model_dump(), "via": via},
    )


# ============================================================ asistente de alta
@router.post(
    "/tenants/{tenant_id}/nodes/onboard",
    response_model=NodeOnboarded,
    status_code=status.HTTP_201_CREATED,
    responses={**_WRITE_ERR, 413: {"model": Problem}, 415: {"model": Problem}},
)
async def onboard_node(
    tenant_id: Slug,
    body: NodeOnboard,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> NodeOnboarded:
    """Registra el nodo, su ficha v1 (y su foto) y emite la credencial MQTT, todo en una
    transacción. La contraseña se entrega una sola vez."""
    await require_tenant_role(db, tenant_id, user, "operator")
    if body.profile.hardware.platform == "simulated":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Los nodos simulados se crean desde el simulador (/simulations)",
        )
    await _device_type_schema(db, body.node.device_type_id, body.node.device_type_version)
    photo_bytes = (
        profiles.decode_base64_photo(body.photo.content_type, body.photo.data_base64)
        if body.photo
        else None
    )
    await _insert_node(db, tenant_id, body.node, user, "onboarding")
    photo_id = None
    if body.photo and photo_bytes is not None:
        photo = await profiles.insert_photo(
            db,
            tenant_id=tenant_id,
            node_id=body.node.node_id,
            content_type=body.photo.content_type,
            data=photo_bytes,
            user=user,
        )
        photo_id = photo.photo_id
    await profiles.insert_profile_version(
        db,
        tenant_id=tenant_id,
        node_id=body.node.node_id,
        profile=body.profile,
        photo_id=photo_id,
        change_note="Alta del nodo",
        user=user,
        previous=None,
    )
    secret = await _issue_credential(
        db, settings, tenant_id=tenant_id, node_id=body.node.node_id, user=user
    )
    await db.commit()
    node = await load_node(db, body.node.node_id)
    profile = await profiles.current_profile(db, body.node.node_id)
    assert node is not None and profile is not None
    return NodeOnboarded(node=node, mqtt=secret, profile=profile)


# ============================================================ ficha versionada
@router.get("/nodes/{node_id}/profile", response_model=NodeProfile, responses=_ERR)
async def get_profile(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NodeProfile:
    await _authorize_node(db, node_id, user, "viewer")
    profile = await profiles.current_profile(db, node_id)
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El nodo aún no tiene ficha")
    return profile


@router.get("/nodes/{node_id}/profile/versions", response_model=list[NodeProfile], responses=_ERR)
async def list_profile_versions(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[NodeProfile]:
    """Todas las versiones de la ficha, de la más reciente a la primera."""
    await _authorize_node(db, node_id, user, "viewer")
    return await profiles.profile_versions(db, node_id)


@router.put("/nodes/{node_id}/profile", response_model=NodeProfile, responses=_WRITE_ERR)
async def update_profile(
    node_id: Slug,
    body: NodeProfileUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NodeProfile:
    """Publica una versión nueva de la ficha. Las anteriores no cambian nunca."""
    row = await _authorize_node(db, node_id, user, "operator", lock=True)
    if row.status == "retired":
        raise HTTPException(status.HTTP_409_CONFLICT, "Un nodo dado de baja no cambia de ficha")
    previous = await profiles.current_profile(db, node_id)
    current_version = previous.version if previous else 0
    if body.expected_version != current_version:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"La ficha cambió mientras la editabas (versión actual {current_version}); "
            "recarga y vuelve a aplicar tus cambios",
        )
    was_simulated = previous is not None and previous.profile.hardware.platform == "simulated"
    if was_simulated != (body.profile.hardware.platform == "simulated"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Un nodo simulado no pasa a físico ni al revés: registra otro node_id",
        )
    photo_id = body.photo_id
    if photo_id is None and body.keep_photo and previous is not None:
        photo_id = previous.photo_id
    if photo_id is not None:
        owner = (
            await db.execute(
                text("SELECT node_id FROM node_photos WHERE photo_id = :p"), {"p": photo_id}
            )
        ).scalar_one_or_none()
        if owner != node_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "La foto no es de este nodo")
    same = (
        previous is not None
        and profiles.profile_document(previous.profile) == profiles.profile_document(body.profile)
        and previous.photo_id == photo_id
    )
    if same:
        assert previous is not None
        return previous
    await profiles.insert_profile_version(
        db,
        tenant_id=row.tenant_id,
        node_id=node_id,
        profile=body.profile,
        photo_id=photo_id,
        change_note=body.change_note,
        user=user,
        previous=previous,
    )
    await db.commit()
    profile = await profiles.current_profile(db, node_id)
    assert profile is not None
    return profile


# ============================================================ fotos
_PHOTO_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            ct: {"schema": {"type": "string", "format": "binary"}}
            for ct in ("image/jpeg", "image/png", "image/webp")
        },
    }
}


@router.post(
    "/nodes/{node_id}/photos",
    response_model=Photo,
    status_code=status.HTTP_201_CREATED,
    responses={**_WRITE_ERR, 413: {"model": Problem}, 415: {"model": Problem}},
    openapi_extra=_PHOTO_BODY,
)
async def upload_photo(
    node_id: Slug,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Photo:
    """Sube una foto (JPEG, PNG o WebP, máx. 2 MiB) como cuerpo binario. Para usarla en la
    ficha, publica una versión nueva con su ``photo_id``."""
    row = await _authorize_node(db, node_id, user, "operator")
    if row.status == "retired":
        raise HTTPException(status.HTTP_409_CONFLICT, "Un nodo dado de baja no cambia de foto")
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > profiles.MAX_PHOTO_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "La foto supera 2 MiB")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > profiles.MAX_PHOTO_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "La foto supera 2 MiB")
        chunks.append(chunk)
    data = profiles.decode_photo(content_type, b"".join(chunks))
    photo = await profiles.insert_photo(
        db,
        tenant_id=row.tenant_id,
        node_id=node_id,
        content_type=content_type,
        data=data,
        user=user,
    )
    await db.commit()
    return photo


@router.get("/nodes/{node_id}/photos", response_model=list[Photo], responses=_ERR)
async def list_photos(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Photo]:
    await _authorize_node(db, node_id, user, "viewer")
    rows = (
        await db.execute(
            text(
                "SELECT photo_id, node_id, content_type, octet_length(content) AS size_bytes, "
                "sha256, uploaded_at, uploaded_by FROM node_photos WHERE node_id = :n "
                "ORDER BY photo_id DESC"
            ),
            {"n": node_id},
        )
    ).all()
    return [
        Photo(
            photo_id=r.photo_id,
            node_id=r.node_id,
            content_type=r.content_type,
            size_bytes=r.size_bytes,
            sha256=bytes(r.sha256).hex(),
            uploaded_at=r.uploaded_at,
            uploaded_by=r.uploaded_by,
        )
        for r in rows
    ]


@router.get(
    "/nodes/{node_id}/photos/{photo_id}",
    response_class=Response,
    responses={**_ERR, 200: {"content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}}}},
)
async def get_photo(
    node_id: Slug,
    photo_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await _authorize_node(db, node_id, user, "viewer")
    row = (
        await db.execute(
            text(
                "SELECT content_type, content, sha256 FROM node_photos "
                "WHERE photo_id = :p AND node_id = :n"
            ),
            {"p": photo_id, "n": node_id},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    return Response(
        content=bytes(row.content),
        media_type=row.content_type,
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "ETag": f'"{bytes(row.sha256).hex()}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# ============================================================ kit de conexión
@router.get("/nodes/{node_id}/onboarding-kit", response_model=OnboardingKit, responses=_ERR)
async def onboarding_kit(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> OnboardingKit:
    """Topic, JSON de ejemplo y fragmentos de código. Nunca incluye la contraseña."""
    await _authorize_node(db, node_id, user, "viewer")
    node = (
        await db.execute(
            text(
                "SELECT tenant_id, device_type_id, device_type_version, initial_boot_counter "
                "FROM nodes WHERE node_id = :n"
            ),
            {"n": node_id},
        )
    ).one()
    schema = await _device_type_schema(db, node.device_type_id, node.device_type_version)
    profile = await profiles.current_profile(db, node_id)
    return kit.build_kit(
        tenant_id=node.tenant_id,
        node_id=node_id,
        initial_boot_counter=node.initial_boot_counter,
        device_type_id=node.device_type_id,
        device_type_version=node.device_type_version,
        data_schema=schema,
        broker=BrokerInfo(
            host=settings.mqtt_broker_host,
            port=settings.mqtt_broker_port,
            tls=settings.mqtt_broker_tls,
        ),
        profile=profiles.profile_document(profile.profile) if profile else None,
    )


# ============================================================ validador del contrato
@router.post(
    "/nodes/{node_id}/contract-check",
    response_model=ContractCheckResult,
    responses={**_ERR, 503: {"model": Problem}},
)
async def check_contract(
    node_id: Slug,
    body: ContractCheckIn,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ContractCheckResult:
    """¿Aceptaría el worker este mensaje y cómo lo clasificaría? No guarda nada."""
    await _authorize_node(db, node_id, user, "viewer")
    node = (
        await db.execute(
            text(
                "SELECT node_id, tenant_id, device_type_id, device_type_version, status, "
                "initial_boot_counter FROM nodes WHERE node_id = :n"
            ),
            {"n": node_id},
        )
    ).one()
    topic = body.topic or f"iot/v1/{node.tenant_id}/{node_id}/telemetry"
    profile = await profiles.current_profile(db, node_id)
    try:
        return await contract_check.check_message(
            db,
            node=node,
            payload=body.payload.encode("utf-8", errors="surrogatepass"),
            topic=topic,
            profile=profiles.profile_document(profile.profile) if profile else None,
        )
    except contract_check.WorkerUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None


@router.get(
    "/device-types/{device_type_id}/versions/{version}/fields",
    response_model=DeviceTypeFields,
    responses=_ERR,
)
async def device_type_fields(
    device_type_id: Slug,
    version: int,
    _: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeviceTypeFields:
    """Campos de ``data`` del tipo, con rango y si admiten null (simulador y asistente)."""
    schema = (
        await db.execute(
            text("SELECT data_schema FROM device_types WHERE device_type_id = :d AND version = :v"),
            {"d": device_type_id, "v": version},
        )
    ).scalar_one_or_none()
    if schema is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tipo de dispositivo no encontrado")
    return DeviceTypeFields(
        device_type_id=device_type_id, version=version, fields=simulations.schema_fields(schema)
    )


# ============================================================ nodos simulados
_SIM_SQL = """
SELECT s.node_id, s.tenant_id, s.config, s.config_revision, s.desired_state, s.created_at,
       s.updated_at, s.reported_state, s.reported_config_revision, s.reported_boot_counter,
       s.reported_sample_sequence, s.reported_published, s.reported_pending, s.reported_error,
       s.reported_at, n.alias, n.device_type_id, n.device_type_version, n.status AS node_status
FROM simulated_nodes s JOIN nodes n ON n.node_id = s.node_id
"""


def _simulation(row: Any, warnings: list[str] | None = None) -> Simulation:
    return Simulation(
        node_id=row.node_id,
        tenant_id=row.tenant_id,
        alias=row.alias,
        device_type_id=row.device_type_id,
        device_type_version=row.device_type_version,
        node_status=row.node_status,
        topic=f"iot/v1/{row.tenant_id}/{row.node_id}/telemetry",
        config=SimConfig.model_validate(row.config),
        config_revision=row.config_revision,
        desired_state=row.desired_state,
        created_at=row.created_at,
        updated_at=row.updated_at,
        report=SimulationReport(
            state=row.reported_state,
            config_revision=row.reported_config_revision,
            boot_counter=row.reported_boot_counter,
            sample_sequence=row.reported_sample_sequence,
            published=row.reported_published,
            pending=row.reported_pending,
            error=row.reported_error,
            reported_at=row.reported_at,
        ),
        warnings=warnings or [],
    )


async def _check_sim_config(
    db: AsyncSession, config: SimConfig, dt_id: str, version: int
) -> list[str]:
    schema = await _device_type_schema(db, dt_id, version)
    errors, warnings = simulations.check_config(config, schema)
    if errors:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "La simulación produciría mensajes que el worker rechazaría: "
            + "; ".join(e["message"] for e in errors),
        )
    return warnings


async def _check_running_quota(db: AsyncSession, tenant_id: str) -> None:
    running = (
        await db.execute(
            text(
                "SELECT count(*) FROM simulated_nodes s JOIN nodes n USING (node_id) "
                "WHERE s.tenant_id = :t AND s.desired_state = 'running' AND n.status = 'active'"
            ),
            {"t": tenant_id},
        )
    ).scalar_one()
    if running >= simulations.MAX_RUNNING_PER_TENANT:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Ya hay {running} nodos simulados en marcha (máximo "
            f"{simulations.MAX_RUNNING_PER_TENANT} por tenant); detén alguno",
        )


def _sim_profile(config: SimConfig) -> NodeProfileIn:
    return NodeProfileIn.model_validate(
        {
            "hardware": {
                "platform": "simulated",
                "board": "Simulador de la plataforma",
                "firmware_version": config.firmware,
            },
            "sensors": [{"model": "simulado", "field": f.name} for f in config.fields],
            "connectivity": {
                "kind": "other",
                "network_quality": "intermittent" if config.outage_every_s else "stable",
            },
            "power": {"source": "other"},
            "sampling": {
                "period_ms": round(1000 / config.rate_hz),
                "clock_source": config.time_source,
            },
            "notes": "Nodo simulado: sus datos no son mediciones.",
        }
    )


@sim_router.get("/tenants/{tenant_id}/simulations", response_model=list[Simulation], responses=_ERR)
async def list_simulations(
    tenant_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Simulation]:
    await require_tenant_role(db, tenant_id, user, "viewer")
    rows = (
        await db.execute(
            text(_SIM_SQL + " WHERE s.tenant_id = :t ORDER BY s.node_id"), {"t": tenant_id}
        )
    ).all()
    return [_simulation(r) for r in rows]


@sim_router.post(
    "/tenants/{tenant_id}/simulations",
    response_model=Simulation,
    status_code=status.HTTP_201_CREATED,
    responses=_WRITE_ERR,
)
async def create_simulation(
    tenant_id: Slug,
    body: SimulationCreate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Simulation:
    """Registra un nodo nuevo marcado como simulado y guarda su configuración. El servicio
    ``simulator/`` lo arranca y publica por MQTT al broker real."""
    await require_tenant_role(db, tenant_id, user, "operator")
    warnings = await _check_sim_config(
        db, body.config, body.device_type_id, body.device_type_version
    )
    if body.start:
        await _check_running_quota(db, tenant_id)
    node = NodeCreate(
        node_id=body.node_id,
        alias=body.alias,
        device_type_id=body.device_type_id,
        device_type_version=body.device_type_version,
        initial_boot_counter=0,
    )
    await _insert_node(db, tenant_id, node, user, "simulator")
    await profiles.insert_profile_version(
        db,
        tenant_id=tenant_id,
        node_id=body.node_id,
        profile=_sim_profile(body.config),
        photo_id=None,
        change_note="Alta del nodo simulado",
        user=user,
        previous=None,
    )
    config = body.config.model_dump(mode="json")
    await db.execute(
        text(
            """
            INSERT INTO simulated_nodes (node_id, tenant_id, config, desired_state,
                                         created_by, updated_by)
            VALUES (:n, :t, CAST(:c AS jsonb), :s, :u, :u)
            """
        ),
        {
            "n": body.node_id,
            "t": tenant_id,
            "c": json.dumps(config),
            "s": "running" if body.start else "stopped",
            "u": user.user_id,
        },
    )
    await record_event(
        db,
        event_type="SIMULATION_CREATED",
        actor_id=user.actor_id,
        tenant_id=tenant_id,
        node_id=body.node_id,
        details={"config": config, "desired_state": "running" if body.start else "stopped"},
    )
    await db.commit()
    row = (await db.execute(text(_SIM_SQL + " WHERE s.node_id = :n"), {"n": body.node_id})).one()
    return _simulation(row, warnings)


async def _sim_row(
    db: AsyncSession, node_id: str, user: CurrentUser, role: str, lock: bool = False
) -> Any:
    node = await _authorize_node(db, node_id, user, role, lock=lock)
    row = (
        await db.execute(
            text(_SIM_SQL + " WHERE s.node_id = :n" + (" FOR UPDATE OF s" if lock else "")),
            {"n": node_id},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Este nodo no es simulado")
    return node, row


@sim_router.get("/simulations/{node_id}", response_model=Simulation, responses=_ERR)
async def get_simulation(
    node_id: Slug,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Simulation:
    _, row = await _sim_row(db, node_id, user, "viewer")
    return _simulation(row)


@sim_router.patch("/simulations/{node_id}", response_model=Simulation, responses=_WRITE_ERR)
async def update_simulation(
    node_id: Slug,
    body: SimulationUpdate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Simulation:
    """Arranca, detiene o cambia la configuración (cada cambio sube ``config_revision`` y el
    simulador reinicia el nodo: nuevo ``boot_counter``, como un nodo real reprogramado)."""
    node, row = await _sim_row(db, node_id, user, "operator", lock=True)
    if node.status == "retired":
        raise HTTPException(status.HTTP_409_CONFLICT, "El nodo está dado de baja")
    if body.expected_revision != row.config_revision:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"La simulación cambió (revisión {row.config_revision}); recarga y reintenta",
        )
    warnings: list[str] = []
    before = {"config": row.config, "desired_state": row.desired_state}
    after = dict(before)
    revision = row.config_revision
    if body.config is not None:
        warnings = await _check_sim_config(
            db, body.config, row.device_type_id, row.device_type_version
        )
        new_config = body.config.model_dump(mode="json")
        if new_config != row.config:
            after["config"] = new_config
            revision += 1
    if body.desired_state is not None:
        after["desired_state"] = body.desired_state
        if body.desired_state == "running" and row.desired_state != "running":
            await _check_running_quota(db, row.tenant_id)
    changes = diff(before, after)
    if not changes:
        return _simulation(row, warnings)
    await db.execute(
        text(
            """
            UPDATE simulated_nodes
               SET config = CAST(:c AS jsonb), config_revision = :r, desired_state = :s,
                   updated_at = clock_timestamp(), updated_by = :u
             WHERE node_id = :n
            """
        ),
        {
            "c": json.dumps(after["config"]),
            "r": revision,
            "s": after["desired_state"],
            "u": user.user_id,
            "n": node_id,
        },
    )
    if "config" in changes:
        previous = await profiles.current_profile(db, node_id)
        new_profile = _sim_profile(SimConfig.model_validate(after["config"]))
        if previous is None or profiles.profile_document(
            previous.profile
        ) != profiles.profile_document(new_profile):
            await profiles.insert_profile_version(
                db,
                tenant_id=row.tenant_id,
                node_id=node_id,
                profile=new_profile,
                photo_id=None,
                change_note=f"Configuración de simulación revisión {revision}",
                user=user,
                previous=previous,
            )
    await record_event(
        db,
        event_type="SIMULATION_UPDATED",
        actor_id=user.actor_id,
        tenant_id=row.tenant_id,
        node_id=node_id,
        details={"config_revision": revision, "changes": changes},
    )
    await db.commit()
    row = (await db.execute(text(_SIM_SQL + " WHERE s.node_id = :n"), {"n": node_id})).one()
    return _simulation(row, warnings)
