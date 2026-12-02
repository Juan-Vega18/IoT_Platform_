"""Modelos de entrada y salida de la API de identidad y catálogo."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

# Mismo patrón que ADR-003 §2 para tenant_id, node_id y device_type_id.
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{2,63}$"
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN)]
Password = Annotated[str, StringConstraints(min_length=12, max_length=1024)]
Role = Literal["owner", "operator", "viewer"]
MAX_SAFE_INTEGER = 9007199254740991  # ADR-003: enteros representables en JSON sin pérdida


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Problem(BaseModel):
    """Error en formato RFC 9457 (``application/problem+json``)."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    errors: list[dict[str, str]] | None = None


# ---------- Autenticación ----------
class LoginRequest(StrictModel):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class RefreshRequest(StrictModel):
    refresh_token: Annotated[str, StringConstraints(min_length=20, max_length=200)]


class LogoutRequest(StrictModel):
    refresh_token: Annotated[str, StringConstraints(min_length=20, max_length=200)] | None = None


class ChangePasswordRequest(StrictModel):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    new_password: Password


class Membership(BaseModel):
    tenant_id: str
    name: str
    role: Role


class User(BaseModel):
    user_id: int
    email: str
    is_active: bool
    is_platform_admin: bool
    created_at: datetime
    memberships: list[Membership]


class Session(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int
    expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    user: User


# ---------- Usuarios ----------
class UserCreate(StrictModel):
    email: EmailStr
    password: Password
    is_platform_admin: bool = False


class UserUpdate(StrictModel):
    is_active: bool | None = None
    is_platform_admin: bool | None = None


# ---------- Tenants ----------
class TenantCreate(StrictModel):
    tenant_id: Slug
    name: Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
    owner_user_id: int | None = Field(
        default=None, description="Usuario que queda como owner del tenant (opcional)"
    )


class TenantUpdate(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]


class Tenant(BaseModel):
    tenant_id: str
    name: str
    created_at: datetime
    role: Role | None = Field(default=None, description="Rol del usuario actual en el tenant")


class MemberUpsert(StrictModel):
    role: Role


class Member(BaseModel):
    tenant_id: str
    user_id: int
    email: str
    role: Role


class AuditEvent(BaseModel):
    audit_event_id: int
    occurred_at: datetime
    actor_type: str
    actor_id: str
    event_type: str
    severity: Literal["INFO", "WARNING", "CRITICAL"]
    tenant_id: str | None
    node_id: str | None
    details: dict[str, Any]


class AuditEventPage(BaseModel):
    items: list[AuditEvent]
    next_cursor: str | None


# ---------- Tipos de dispositivo ----------
class DeviceTypeCreate(StrictModel):
    device_type_id: Slug
    version: int = Field(ge=1, description="Debe ser la última versión publicada + 1")
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    data_schema: dict[str, Any] = Field(description="JSON Schema (2020-12) del objeto `data`")


class DeviceType(BaseModel):
    device_type_id: str
    version: int
    description: str | None
    schema_sha256: str = Field(description="SHA-256 (hex) de la forma canónica JCS del esquema")
    data_schema: dict[str, Any]
    created_at: datetime
    node_count: int


# ---------- Nodos ----------
class NodeCreate(StrictModel):
    node_id: Slug
    alias: Annotated[str, StringConstraints(max_length=120, strip_whitespace=True)] | None = None
    device_type_id: Slug
    device_type_version: int = Field(ge=1)
    initial_boot_counter: int = Field(default=0, ge=0, le=MAX_SAFE_INTEGER)


class NodeUpdate(StrictModel):
    alias: Annotated[str, StringConstraints(max_length=120, strip_whitespace=True)] | None = None
    device_type_version: int | None = Field(default=None, ge=1)


class NodeRetire(StrictModel):
    reason: Annotated[str, StringConstraints(min_length=3, max_length=500, strip_whitespace=True)]


class NodeState(BaseModel):
    last_seen_at: datetime
    last_boot_counter: int
    last_sample_sequence: int
    last_observation_id: int
    firmware: str | None = None


HealthStatus = Literal["receiving", "late", "silent", "never", "retired"]


class NodeHealth(BaseModel):
    status: HealthStatus
    expected_period_ms: int | None
    received_24h: int
    missing_now: int
    duplicates_24h: int
    out_of_order_24h: int
    conflicts_total: int
    rejected_24h: int
    boot_regressions_total: int
    time_quality_last: Literal["SYNCED", "UNSYNCED", "NO_DEVICE_TIME"] | None


class MqttCredentialInfo(BaseModel):
    credential_id: int
    mqtt_username: str
    mqtt_client_id: str
    publish_topics: list[str]
    subscribe_topics: list[str]
    issued_at: datetime
    issued_by: int
    revoked_at: datetime | None
    revoke_reason: str | None


class Node(BaseModel):
    node_id: str
    tenant_id: str
    alias: str | None
    device_type_id: str
    device_type_version: int
    initial_boot_counter: int
    status: Literal["active", "retired"]
    created_at: datetime
    retired_at: datetime | None
    topic: str
    state: NodeState | None
    health: NodeHealth
    mqtt_credential: MqttCredentialInfo | None = Field(
        default=None, description="Credencial MQTT activa (sin secreto)"
    )


class MqttSecret(BaseModel):
    """Se entrega UNA sola vez; la API solo guarda el hash argon2id."""

    credential_id: int
    client_id: str
    username: str
    password: str
    host: str
    port: int
    tls: bool
    topic: str
    publish_topics: list[str]
    subscribe_topics: list[str]


class NodeCreated(BaseModel):
    node: Node
    mqtt: MqttSecret


class CredentialRevoke(StrictModel):
    reason: Annotated[str, StringConstraints(min_length=3, max_length=500)] | None = None
