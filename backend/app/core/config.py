"""Configuración de la API, leída del entorno (prefijo ``IOT_API_``).

Los secretos son ``SecretStr``: nunca aparecen en ``repr`` ni en logs.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IOT_API_", env_file=".env", extra="ignore")

    # Login con el rol iot_api (ADR-004 §6): SELECT de evidencia, escritura solo de catálogo.
    database_url: SecretStr
    db_pool_size: int = Field(default=10, ge=1, le=200)

    jwt_secret: SecretStr
    jwt_issuer: str = "iot-platform"
    jwt_audience: str = "iot-api"
    access_token_ttl_s: int = Field(default=900, ge=60, le=3600)
    refresh_token_ttl_s: int = Field(default=30 * 24 * 3600, ge=3600, le=180 * 24 * 3600)

    # Bloqueo por intentos fallidos de login (por email, ventana deslizante).
    login_max_failures: int = Field(default=10, ge=1)
    login_failure_window_s: int = Field(default=900, ge=60)

    # Datos que se entregan al nodo junto con su credencial MQTT.
    mqtt_broker_host: str = "localhost"
    mqtt_broker_port: int = 8883
    mqtt_broker_tls: bool = True

    cors_origins: list[str] = []

    @field_validator("jwt_secret")
    @classmethod
    def _secret_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("IOT_API_JWT_SECRET debe tener al menos 32 caracteres")
        return value

    def async_database_url(self) -> str:
        url = self.database_url.get_secret_value()
        for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]
