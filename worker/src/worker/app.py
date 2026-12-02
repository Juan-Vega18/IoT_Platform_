"""Arranque de la ingesta MQTT con persistencia en PostgreSQL."""

import logging
import os

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from worker.config import Settings
from worker.mqtt.client import IngestClient
from worker.persistence.registry_pg import PgRegistry
from worker.persistence.repository import IngestRepository

_LOGGER = logging.getLogger(__name__)
_CONNECT_TIMEOUT_SECONDS = 3


def _database_conninfo(settings: Settings) -> str:
    url = settings.database_url.get_secret_value()
    options = conninfo_to_dict(url).get("options", os.getenv("PGOPTIONS", ""))
    return make_conninfo(
        url,
        connect_timeout=_CONNECT_TIMEOUT_SECONDS,
        options=(
            f"{options} -c lock_timeout={settings.db_lock_timeout_ms} "
            f"-c statement_timeout={settings.db_statement_timeout_ms}"
        ),
    )


def _build_client(settings: Settings, conninfo: str) -> IngestClient:
    registry = PgRegistry(lambda: psycopg.connect(conninfo))
    repository = IngestRepository(
        conninfo,
        registry,
        receiver_id=settings.mqtt_client_id,
        broker_id=settings.broker_id,
        max_payload_bytes=settings.max_payload_bytes,
    )
    # El repositorio serializa las transacciones de ingesta y del hilo de red.
    return IngestClient(
        settings, handler=repository, events=repository, on_stopped=repository.close
    )


def build_app(settings: Settings) -> IngestClient:
    """Construye el cliente con su registro y su repositorio PostgreSQL."""
    return _build_client(settings, _database_conninfo(settings))


def run(settings: Settings) -> int:
    """Ejecuta la ingesta hasta el cierre y devuelve el código de salida."""
    try:
        conninfo = _database_conninfo(settings)
        with psycopg.connect(conninfo, autocommit=True) as conn:
            row = conn.execute("SELECT to_regclass('raw_messages')").fetchone()
    except Exception as error:
        _LOGGER.error("No se pudo comprobar PostgreSQL al arrancar (%s)", type(error).__name__)
        return 1
    if row is None or row[0] is None:
        _LOGGER.error("Falta la tabla raw_messages en PostgreSQL. Aplica las migraciones.")
        return 1

    try:
        _build_client(settings, conninfo).run_forever()
    except Exception as error:
        _LOGGER.error("El worker terminó con un error (%s)", type(error).__name__)
        return 1
    return 0
