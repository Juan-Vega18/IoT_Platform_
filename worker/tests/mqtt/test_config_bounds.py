"""Límites de los cuatro bytes de la expiración de sesión MQTT 5."""

import pytest
from pydantic import ValidationError


def test_session_expiry_accepts_maximum(settings_factory):
    maximum = 2**32 - 1
    settings = settings_factory(mqtt_session_expiry_seconds=maximum)
    assert settings.mqtt_session_expiry_seconds == maximum


def test_session_expiry_rejects_overflow(settings_factory):
    with pytest.raises(ValidationError) as rejected:
        settings_factory(mqtt_session_expiry_seconds=2**32)

    assert rejected.value.errors(include_input=False, include_url=False)[0]["loc"] == (
        "mqtt_session_expiry_seconds",
    )
