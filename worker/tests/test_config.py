"""Pruebas de la configuración del worker (T2.2)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from worker.config import Settings

WORKER_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = WORKER_DIR / "src"

MQTT_PASSWORD = "s3cr3t-test-pw"
DATABASE_PASSWORD = "s3cr3t-db-test-pw"

BASE_ENV: dict[str, str] = {
    "MQTT_HOST": "localhost",
    "MQTT_PORT": "1883",
    "MQTT_TLS": "false",
    "MQTT_PROTOCOL": "5",
    "MQTT_USERNAME": "worker",
    "MQTT_PASSWORD": MQTT_PASSWORD,
    "MQTT_CLIENT_ID": "worker-test-1",
    "MQTT_SESSION_EXPIRY_SECONDS": "604800",
    "MQTT_SHARED_GROUP": "ingesta",
    "MQTT_TENANT_FILTER": "+",
    "MQTT_QOS": "1",
    "BROKER_ID": "mosquitto-test",
    "DATABASE_URL": (
        f"postgresql://iot:{DATABASE_PASSWORD}@localhost:5432/iot_test"
    ),
    "MAX_PAYLOAD_BYTES": "16384",
}

_ENV_VAR_NAMES = (
    "MQTT_HOST",
    "MQTT_PORT",
    "MQTT_TLS",
    "MQTT_CA_FILE",
    "MQTT_PROTOCOL",
    "MQTT_USERNAME",
    "MQTT_PASSWORD",
    "MQTT_CLIENT_ID",
    "MQTT_SESSION_EXPIRY_SECONDS",
    "MQTT_SHARED_GROUP",
    "MQTT_TENANT_FILTER",
    "MQTT_QOS",
    "BROKER_ID",
    "DATABASE_URL",
    "MAX_PAYLOAD_BYTES",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    """Aísla el entorno y evita leer un ``.env`` real durante las pruebas."""
    monkeypatch.chdir(tmp_path)
    for name in _ENV_VAR_NAMES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _apply_env(monkeypatch: pytest.MonkeyPatch, **overrides: str | None) -> None:
    values: dict[str, str] = dict(BASE_ENV)
    for name, value in overrides.items():
        if value is None:
            values.pop(name, None)
        else:
            values[name] = value
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_host_remoto_sin_tls_falla(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_HOST="broker.example.org", MQTT_TLS="false")

    with pytest.raises(ValidationError, match="mqtt_tls"):
        Settings(_env_file=None)


def test_host_remoto_con_tls_carga(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_HOST="broker.example.org", MQTT_PORT="8883", MQTT_TLS="true")

    settings = Settings(_env_file=None)

    assert settings.mqtt_host == "broker.example.org"
    assert settings.mqtt_tls is True


def test_localhost_sin_tls_carga(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env)

    settings = Settings(_env_file=None)

    assert settings.mqtt_host == "localhost"
    assert settings.mqtt_tls is False


def test_postgres_remoto_sin_sslmode_falla_sin_revelar_contrasena(
    clean_env: pytest.MonkeyPatch,
) -> None:
    _apply_env(
        clean_env,
        DATABASE_URL=f"postgresql://iot:{DATABASE_PASSWORD}@db.example.org:5432/iot_test",
    )

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "DATABASE_URL" in str(error.value)
    assert DATABASE_PASSWORD not in str(error.value)


def test_postgres_remoto_con_sslmode_verifica_full_carga(
    clean_env: pytest.MonkeyPatch,
) -> None:
    _apply_env(
        clean_env,
        DATABASE_URL=(
            f"postgresql://iot:{DATABASE_PASSWORD}@db.example.org:5432/iot_test"
            "?sslmode=verify-full"
        ),
    )

    settings = Settings(_env_file=None)

    assert settings.database_url.get_secret_value().endswith("?sslmode=verify-full")


def test_postgres_local_sin_sslmode_carga(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(
        clean_env,
        DATABASE_URL=f"postgresql://iot:{DATABASE_PASSWORD}@127.0.0.1:5432/iot_test",
    )

    settings = Settings(_env_file=None)

    assert "@127.0.0.1:" in settings.database_url.get_secret_value()


def test_secretos_no_aparecen_en_representaciones(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env)
    settings = Settings(_env_file=None)

    summary = settings.safe_summary()
    representations = [
        repr(settings),
        str(settings),
        settings.model_dump_json(),
        repr(summary),
        json.dumps(summary, default=str),
    ]

    for text in representations:
        assert MQTT_PASSWORD not in text
        assert DATABASE_PASSWORD not in text

    assert summary["database_url"] == "postgresql://iot:***@localhost:5432/iot_test"


def test_usuario_sin_contrasena_falla(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_PASSWORD=None)

    with pytest.raises(ValidationError, match="mqtt_username"):
        Settings(_env_file=None)


def test_suscripciones_compartidas(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_SUBSCRIPTION_MODE="shared")

    settings = Settings(_env_file=None)

    assert settings.telemetry_subscription == "$share/ingesta/iot/v1/+/+/telemetry"
    assert settings.status_subscription == "$share/ingesta/iot/v1/+/+/status"
    assert settings.mqtt_connect_client_id == settings.mqtt_client_id


def test_modo_exclusivo_por_defecto_sin_share(clean_env: pytest.MonkeyPatch) -> None:
    """ADR-008: suscripción normal, que el broker restaura con la sesión."""
    _apply_env(clean_env)

    settings = Settings(_env_file=None)

    assert settings.mqtt_subscription_mode == "exclusive"
    assert settings.telemetry_subscription == "iot/v1/+/+/telemetry"
    assert settings.status_subscription == "iot/v1/+/+/status"
    assert settings.mqtt_connect_client_id == "ingesta-all"
    assert settings.safe_summary()["mqtt_connect_client_id"] == "ingesta-all"


def test_sesion_exclusiva_explicita_y_derivada(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_SESSION_CLIENT_ID="ingesta-prod")
    assert Settings(_env_file=None).mqtt_connect_client_id == "ingesta-prod"

    long_group = "g" * 60
    clean_env.delenv("MQTT_SESSION_CLIENT_ID")
    _apply_env(clean_env, MQTT_SHARED_GROUP=long_group,
               MQTT_TENANT_FILTER="tenant-a")
    derived = Settings(_env_file=None).mqtt_connect_client_id
    assert derived.startswith("ingesta-") and len(derived) <= 64
    assert derived == Settings(_env_file=None).mqtt_connect_client_id

    _apply_env(clean_env, MQTT_TENANT_FILTER="tenant-b")
    assert Settings(_env_file=None).mqtt_connect_client_id != derived


def test_sesion_exclusiva_vacia_se_deriva(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_SESSION_CLIENT_ID="")
    assert Settings(_env_file=None).mqtt_connect_client_id == "ingesta-all"


def test_sesion_exclusiva_invalida(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_SESSION_CLIENT_ID="con espacio")
    with pytest.raises(ValidationError, match="mqtt_session_client_id"):
        Settings(_env_file=None)


def test_protocolo_311_desde_texto(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_PROTOCOL="3.1.1")

    settings = Settings(_env_file=None)

    assert settings.mqtt_protocol == 311


def test_ca_file_vacia_equivale_a_ca_del_sistema(clean_env: pytest.MonkeyPatch) -> None:
    _apply_env(clean_env, MQTT_CA_FILE="")

    settings = Settings(_env_file=None)

    assert settings.mqtt_ca_file is None


def test_fuente_sin_el_proveedor_inicial() -> None:
    forbidden = "hivemq"
    offenders = [
        str(path.relative_to(WORKER_DIR))
        for path in SRC_DIR.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix != ".pyc"
        and forbidden in path.read_text(encoding="utf-8", errors="ignore").lower()
    ]

    assert offenders == []


def test_python_m_worker_con_configuracion_invalida_sale_con_codigo_2(
    clean_env: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _apply_env(clean_env, MQTT_HOST="broker.example.org", MQTT_TLS="false")

    result = subprocess.run(
        [sys.executable, "-m", "worker"],
        cwd=tmp_path,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert MQTT_PASSWORD not in result.stderr
    assert DATABASE_PASSWORD not in result.stderr


def test_python_m_worker_con_configuracion_valida_sale_con_codigo_0(
    clean_env: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _apply_env(clean_env)

    result = subprocess.run(
        [sys.executable, "-m", "worker", "--check-config"],
        cwd=tmp_path,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert MQTT_PASSWORD not in result.stderr
    assert DATABASE_PASSWORD not in result.stderr
