"""Modelos del alta robusta de nodos: ficha técnica, fotos, kit de conexión, validador
del contrato y nodos simulados.

La ficha es **descriptiva**: no cambia la identidad ni el contrato. Se guarda versionada
para poder conectarla después con lógica (alertas por Wi-Fi inestable, periodo esperado,
reloj esperado...). Nunca guarda secretos: ni contraseñas de Wi-Fi ni de MQTT.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas import MqttSecret, Node, NodeCreate, Slug

PROFILE_SCHEMA_VERSION = 1


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Text40 = Annotated[str, StringConstraints(max_length=40, strip_whitespace=True)]
Text80 = Annotated[str, StringConstraints(max_length=80, strip_whitespace=True)]
Text200 = Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)]
# Nombre de un campo de ``data`` (ADR-003: la unidad va en el nombre, p. ej. temperature_c).
DataField = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]

Platform = Literal[
    "esp32", "esp8266", "raspberry-pi", "arduino", "stm32", "rp2040", "simulated", "other"
]
ConnectivityKind = Literal["wifi", "ethernet", "cellular", "lora", "nbiot", "other"]
NetworkQuality = Literal["stable", "intermittent", "unknown"]
PowerSource = Literal["mains", "usb", "battery", "solar", "poe", "other"]
ClockSource = Literal["NTP", "GPS", "RTC", "ESTIMATED", "NONE"]


class Hardware(_Strict):
    platform: Platform = Field(description="Familia del microcontrolador o placa")
    board: Text80 | None = Field(
        default=None, description="Placa concreta, p. ej. ESP32-DevKitC V4"
    )
    mcu_model: Text80 | None = Field(
        default=None, description="Módulo o chip, p. ej. ESP32-WROOM-32E"
    )
    mcu_revision: Text40 | None = Field(
        default=None, description="Revisión del silicio o de la placa"
    )
    firmware_version: Text80 | None = Field(
        default=None, description="Versión esperada; se compara con node.firmware de cada mensaje"
    )


class Sensor(_Strict):
    model: Annotated[str, StringConstraints(min_length=1, max_length=80, strip_whitespace=True)]
    field: DataField | None = Field(default=None, description="Campo de `data` que produce")
    unit: Text40 | None = None
    notes: Text200 | None = None


class Location(_Strict):
    site: Text80 | None = None
    room: Text80 | None = None
    description: Text200 | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    elevation_m: float | None = Field(default=None, ge=-500, le=9000)


class Connectivity(_Strict):
    kind: ConnectivityKind
    network_quality: NetworkQuality = Field(
        default="unknown", description="stable = red estable; intermittent = cortes esperados"
    )
    network_name: Text80 | None = Field(
        default=None, description="SSID o APN, sin contraseña (la ficha nunca guarda secretos)"
    )
    expected_rssi_dbm: int | None = Field(default=None, ge=-130, le=0)
    notes: Text200 | None = None


class Power(_Strict):
    source: PowerSource
    battery_capacity_mah: int | None = Field(default=None, ge=1, le=10_000_000)
    has_backup: bool = False


class SamplingPlan(_Strict):
    period_ms: int | None = Field(default=None, ge=10, le=86_400_000)
    clock_source: ClockSource = Field(
        default="NONE", description="Fuente de reloj esperada (time.source del contrato)"
    )


class NodeProfileIn(_Strict):
    """Ficha técnica del nodo. Cada cambio crea una versión nueva y auditada."""

    profile_schema: Literal[1] = 1
    hardware: Hardware
    sensors: list[Sensor] = Field(default_factory=list, max_length=32)
    location: Location = Field(default_factory=Location)
    connectivity: Connectivity
    power: Power = Field(default_factory=lambda: Power(source="other"))
    sampling: SamplingPlan = Field(default_factory=SamplingPlan)
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None


class PhotoIn(_Strict):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    data_base64: Annotated[str, StringConstraints(min_length=4, max_length=2_900_000)]


class NodeProfile(BaseModel):
    node_id: str
    version: int
    profile: NodeProfileIn
    profile_sha256: str
    photo_id: int | None
    change_note: str | None
    created_at: datetime
    created_by: int
    created_by_email: str | None = None


class NodeProfileUpdate(_Strict):
    profile: NodeProfileIn
    expected_version: int = Field(
        ge=0, description="Versión que editaste (0 si no había ficha); si cambió, 409"
    )
    photo_id: int | None = Field(default=None, description="Foto ya subida de este nodo")
    keep_photo: bool = Field(default=True, description="Conservar la foto de la versión anterior")
    change_note: Annotated[str, StringConstraints(max_length=500)] | None = None


class Photo(BaseModel):
    photo_id: int
    node_id: str
    content_type: str
    size_bytes: int
    sha256: str
    uploaded_at: datetime
    uploaded_by: int


class NodeOnboard(_Strict):
    node: NodeCreate
    profile: NodeProfileIn
    photo: PhotoIn | None = None


class NodeOnboarded(BaseModel):
    node: Node
    mqtt: MqttSecret = Field(description="Se muestra UNA vez; la API solo guarda el hash")
    profile: NodeProfile


# ---------- Kit de conexión ----------
class Snippet(BaseModel):
    id: str
    title: str
    platforms: list[str]
    language: str
    filename: str
    code: str
    notes: list[str]


class BrokerInfo(BaseModel):
    host: str
    port: int
    tls: bool


class OnboardingKit(BaseModel):
    node_id: str
    tenant_id: str
    client_id: str
    username: str
    password_placeholder: str = Field(
        description="Marcador de la contraseña en los fragmentos; la interfaz lo sustituye "
        "por la contraseña recién emitida (que nunca vuelve a salir de la API)"
    )
    broker: BrokerInfo
    topic: str
    status_topic: str
    initial_boot_counter: int
    device_type_id: str
    device_type_version: int
    example_payload: dict[str, Any]
    example_status: dict[str, Any]
    rules: list[str]
    snippets: list[Snippet]


# ---------- Validador del contrato ----------
class ContractCheckIn(_Strict):
    payload: Annotated[str, StringConstraints(max_length=65_536)]
    topic: Annotated[str, StringConstraints(max_length=300)] | None = Field(
        default=None, description="Por defecto, el topic de telemetría del nodo"
    )


class CheckFinding(BaseModel):
    level: Literal["error", "warning", "info", "ok"]
    code: str
    path: str | None = None
    message: str
    hint: str | None = None


class ContractCheckResult(BaseModel):
    accepted: bool = Field(description="Lo aceptaría el worker (validation_status = ACCEPTED)")
    rejection_code: str | None
    topic: str
    message_type: str | None = None
    identity: dict[str, int | str] | None = None
    time_quality: str | None = None
    predicted_classification: str | None = Field(
        default=None,
        description="NEW, DUPLICATED, IDENTITY_CONFLICT, GAP u OUT_OF_ORDER según lo ya guardado",
    )
    findings: list[CheckFinding]
    observation_sha256: str | None = None


# ---------- Nodos simulados ----------
class SimField(_Strict):
    name: DataField
    base: float = Field(ge=-1e9, le=1e9)
    amplitude: float = Field(default=0.0, ge=0, le=1e9)
    period_s: float = Field(default=600.0, ge=1, le=7 * 86_400)
    noise_sd: float = Field(default=0.0, ge=0, le=1e9)
    null_rate: float = Field(default=0.0, ge=0, le=1)
    decimals: int = Field(default=3, ge=0, le=6)


Scalar = str | int | float | bool | None


class SimConfig(_Strict):
    """Cómo se comporta el nodo simulado. Lo ejecuta el servicio ``simulator/``."""

    rate_hz: float = Field(default=1.0, ge=0.01, le=5)
    time_source: Literal["NTP", "ESTIMATED", "NONE"] = "NTP"
    clock_offset_s: float = Field(default=0.0, ge=-3600, le=3600)
    fields: list[SimField] = Field(min_length=1, max_length=16)
    constants: dict[DataField, Scalar] = Field(default_factory=dict, max_length=16)
    reboot_every_s: float | None = Field(default=None, ge=30, le=7 * 86_400)
    outage_every_s: float | None = Field(default=None, ge=30, le=7 * 86_400)
    outage_duration_s: float = Field(default=20.0, ge=1, le=3600)
    gap_rate: float = Field(default=0.0, ge=0, le=0.5)
    duplicate_rate: float = Field(default=0.0, ge=0, le=0.5)
    firmware: Annotated[str, StringConstraints(min_length=1, max_length=40)] = "sim-1.0"
    seed: int = Field(default=0, ge=0, le=2**31 - 1)

    @model_validator(mode="after")
    def _unique_fields(self) -> SimConfig:
        names = [f.name for f in self.fields]
        if len(set(names)) != len(names):
            raise ValueError("Cada campo simulado aparece una sola vez")
        if set(names) & set(self.constants):
            raise ValueError("Un campo no puede ser simulado y constante a la vez")
        return self


class SimulationCreate(_Strict):
    node_id: Slug
    alias: Annotated[str, StringConstraints(max_length=120, strip_whitespace=True)] | None = None
    device_type_id: Slug
    device_type_version: int = Field(ge=1)
    config: SimConfig
    start: bool = True


class SimulationUpdate(_Strict):
    expected_revision: int = Field(ge=1)
    config: SimConfig | None = None
    desired_state: Literal["running", "stopped"] | None = None


class SimulationReport(BaseModel):
    state: Literal["running", "stopped", "error"] | None
    config_revision: int | None
    boot_counter: int | None
    sample_sequence: int | None
    published: int | None
    pending: int | None
    error: str | None
    reported_at: datetime | None


class Simulation(BaseModel):
    node_id: str
    tenant_id: str
    alias: str | None
    device_type_id: str
    device_type_version: int
    node_status: Literal["active", "retired"]
    topic: str
    config: SimConfig
    config_revision: int
    desired_state: Literal["running", "stopped"]
    created_at: datetime
    updated_at: datetime
    report: SimulationReport
    warnings: list[str] = Field(default_factory=list)


class SimulationPreviewField(BaseModel):
    name: str
    numeric: bool
    nullable: bool
    minimum: float | None
    maximum: float | None
    required: bool
    enum: list[Any] | None


class DeviceTypeFields(BaseModel):
    device_type_id: str
    version: int
    fields: list[SimulationPreviewField]
