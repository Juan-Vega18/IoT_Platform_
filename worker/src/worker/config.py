"""Configuración del worker cargada desde el entorno.

Los nombres de las variables siguen ADR-002 §2. La configuración completa se
documenta en ``worker/.env.v1.example``.
"""

from __future__ import annotations

import re
from ipaddress import ip_address
from pathlib import Path
from typing import Literal, Self
from urllib.parse import parse_qs, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


class Settings(BaseSettings):
    """Variables de entorno del worker, sin prefijo y sin distinguir mayúsculas."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    # Broker MQTT (ADR-002 §2).
    mqtt_host: str = Field(min_length=1)
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_tls: bool = False
    mqtt_ca_file: Path | None = None
    mqtt_protocol: Literal[5, 311] = 5
    mqtt_username: str | None = None
    mqtt_password: SecretStr | None = None
    mqtt_client_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    mqtt_session_expiry_seconds: int = Field(default=604800, ge=1, le=4294967295)
    mqtt_shared_group: str = "ingesta"
    mqtt_tenant_filter: str = "+"
    mqtt_qos: Literal[1] = 1

    # Identidad del broker de origen, guardada en raw_messages.broker_id (ADR-004).
    broker_id: str = Field(min_length=1)

    # PostgreSQL.
    database_url: SecretStr
    db_lock_timeout_ms: int = Field(default=15000, ge=1, le=2147483647)
    db_statement_timeout_ms: int = Field(default=30000, ge=1, le=2147483647)

    # Límite del payload del contrato v1 (16 KiB, ADR-003 §3).
    max_payload_bytes: int = Field(default=16384, ge=1)

    @field_validator("mqtt_host")
    @classmethod
    def _validate_mqtt_host(cls, value: str) -> str:
        message = "MQTT_HOST debe ser un nombre de host o una dirección IP."
        if any(char in "@/\\[]?#" or char.isspace() for char in value):
            raise ValueError(message)
        try:
            ip_address(value)
        except ValueError:
            hostname = value.removesuffix(".")
            if len(hostname) > 253 or not all(
                _HOST_LABEL.fullmatch(label) for label in hostname.split(".")
            ):
                raise ValueError(message) from None
        return value

    @field_validator("mqtt_ca_file", mode="before")
    @classmethod
    def _normalize_ca_file(cls, value: object) -> object:
        """Un valor vacío significa usar la CA del sistema."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("mqtt_protocol", mode="before")
    @classmethod
    def _normalize_mqtt_protocol(cls, value: object) -> object:
        """Acepta ``5``, ``"5"``, ``311``, ``"311"`` y ``"3.1.1"``."""
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"5", "5.0", "mqtt5", "mqttv5"}:
                return 5
            if normalized in {"311", "3.1.1", "mqtt3", "mqtt3.1.1", "mqttv3.1.1"}:
                return 311
        return value

    @field_validator("mqtt_qos", mode="before")
    @classmethod
    def _normalize_mqtt_qos(cls, value: object) -> object:
        """El entorno entrega texto; el contrato solo admite QoS 1."""
        if isinstance(value, str) and value.strip() == "1":
            return 1
        return value

    @field_validator("mqtt_shared_group")
    @classmethod
    def _validate_shared_group(cls, value: str) -> str:
        """El grupo compartido no puede vaciar ni romper el topic de ``$share``."""
        if not value or any(char in value for char in "/+#"):
            raise ValueError(
                "mqtt_shared_group no puede estar vacío ni contener '/', '+' o '#'."
            )
        return value

    @field_validator("mqtt_tenant_filter")
    @classmethod
    def _validate_tenant_filter(cls, value: str) -> str:
        """El filtro de tenant admite comodines de un nivel, no separadores."""
        if not value or any(char in value for char in "/#"):
            raise ValueError("mqtt_tenant_filter no puede estar vacío ni contener '/' o '#'.")
        return value

    @model_validator(mode="after")
    def _enforce_production_guard(self) -> Self:
        """Fuera de localhost el broker debe ir siempre por TLS (ADR-002 §1)."""
        host = self.mqtt_host.lower()
        if host not in _LOCAL_HOSTS and not self.mqtt_tls:
            raise ValueError(
                "mqtt_tls debe ser True cuando mqtt_host no es local. La conexión sin TLS "
                "solo se permite en localhost, 127.0.0.1 o ::1."
            )
        has_username = self.mqtt_username is not None
        has_password = self.mqtt_password is not None
        if has_username != has_password:
            raise ValueError(
                "mqtt_username y mqtt_password deben configurarse juntos "
                "o dejarse ambos vacíos."
            )
        self._enforce_database_tls()
        return self

    def _enforce_database_tls(self) -> None:
        """Exige TLS para PostgreSQL remoto sin exponer credenciales en el error."""
        raw_url = self.database_url.get_secret_value()
        try:
            parts = urlsplit(raw_url)
            host = (parts.hostname or "").strip("[]").lower()
            sslmodes = parse_qs(parts.query).get("sslmode", [])
        except ValueError:
            host = ""
            sslmodes = []

        if host and host not in _LOCAL_HOSTS and not any(
            mode.lower() in {"require", "verify-ca", "verify-full"}
            for mode in sslmodes
        ):
            raise ValueError(
                "DATABASE_URL debe incluir sslmode=require, sslmode=verify-ca o "
                "sslmode=verify-full cuando el host de PostgreSQL no es local."
            )

    @property
    def telemetry_subscription(self) -> str:
        """Suscripción compartida a telemetría (ADR-003 §2)."""
        return f"$share/{self.mqtt_shared_group}/iot/v1/{self.mqtt_tenant_filter}/+/telemetry"

    @property
    def status_subscription(self) -> str:
        """Suscripción compartida a estado/LWT (ADR-003 §2)."""
        return f"$share/{self.mqtt_shared_group}/iot/v1/{self.mqtt_tenant_filter}/+/status"

    def masked_database_url(self) -> str:
        """Devuelve la URL de PostgreSQL con la contraseña sustituida por ``***``."""
        raw = self.database_url.get_secret_value()
        try:
            parts = urlsplit(raw)
            username = parts.username or ""
            host = parts.hostname or ""
            port = parts.port
        except ValueError:
            return "<database_url inválida>"
        if not parts.scheme or not host:
            return "<database_url inválida>"
        credentials = f"{username}:***" if username else "***"
        netloc = f"{credentials}@{host}"
        if port is not None:
            netloc = f"{netloc}:{port}"
        path = parts.path or ""
        return f"{parts.scheme}://{netloc}{path}"

    def safe_summary(self) -> dict[str, object]:
        """Resumen apto para logs: nunca incluye la contraseña MQTT ni la de la BD."""
        return {
            "mqtt_host": self.mqtt_host,
            "mqtt_port": self.mqtt_port,
            "mqtt_tls": self.mqtt_tls,
            "mqtt_ca_file": str(self.mqtt_ca_file) if self.mqtt_ca_file is not None else None,
            "mqtt_protocol": self.mqtt_protocol,
            "mqtt_username": self.mqtt_username,
            "mqtt_client_id": self.mqtt_client_id,
            "mqtt_session_expiry_seconds": self.mqtt_session_expiry_seconds,
            "mqtt_shared_group": self.mqtt_shared_group,
            "mqtt_tenant_filter": self.mqtt_tenant_filter,
            "mqtt_qos": self.mqtt_qos,
            "telemetry_subscription": self.telemetry_subscription,
            "status_subscription": self.status_subscription,
            "broker_id": self.broker_id,
            "database_url": self.masked_database_url(),
            "max_payload_bytes": self.max_payload_bytes,
        }

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.safe_summary()!r})"

    def __str__(self) -> str:
        return repr(self)


def load_settings() -> Settings:
    """Carga la configuración desde el entorno y, si existe, desde ``.env``."""
    return Settings()
