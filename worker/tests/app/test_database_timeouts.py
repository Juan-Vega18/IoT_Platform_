"""Validación de los límites de PostgreSQL en ambos modos de arranque."""

from unittest.mock import Mock

import pytest

from worker import __main__ as cli
from worker.config import load_settings


@pytest.fixture
def config_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1/iot_test")
    monkeypatch.setenv("BROKER_ID", "mosquitto-test")
    monkeypatch.setenv("MQTT_HOST", "localhost")
    monkeypatch.setenv("MQTT_CLIENT_ID", "worker-test-timeouts")
    monkeypatch.setenv("DB_LOCK_TIMEOUT_MS", "1")
    monkeypatch.setenv("DB_STATEMENT_TIMEOUT_MS", "1")


@pytest.mark.parametrize("name", ["DB_LOCK_TIMEOUT_MS", "DB_STATEMENT_TIMEOUT_MS"])
@pytest.mark.parametrize("value", ["0", "-1", "1.5", "texto"])
def test_timeout_invalido_sale_con_codigo_2(config_env, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    run = Mock(return_value=1)
    monkeypatch.setattr(cli, "run", run)

    assert cli.main(["--check-config"]) == 2
    assert cli.main([]) == 2
    run.assert_not_called()


def test_settings_acepta_el_timeout_minimo(config_env):
    settings = load_settings()

    assert settings.db_lock_timeout_ms == 1
    assert settings.db_statement_timeout_ms == 1
    assert cli.main(["--check-config"]) == 0
