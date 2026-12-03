"""Arranque de la ingesta MQTT con persistencia en PostgreSQL."""

import logging
import os
import signal
from types import FrameType

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from worker.config import Settings
from worker.leadership import LeaderLock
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


def _build(settings: Settings, conninfo: str) -> tuple[IngestClient, IngestRepository]:
    registry = PgRegistry(
        lambda: psycopg.connect(conninfo),
        reuse_connection=settings.ingest_registry_reuse_connection,
    )
    repository = IngestRepository(
        conninfo,
        registry,
        receiver_id=settings.mqtt_client_id,
        broker_id=settings.broker_id,
        max_payload_bytes=settings.max_payload_bytes,
        defer_writes=settings.ingest_defer_writes,
        overlap_chunk=settings.ingest_overlap_chunk,
        combine_inserts=settings.ingest_combine_inserts,
        batch_classify=settings.ingest_batch_classify,
        pipeline=settings.ingest_pipeline,
        set_flush=settings.ingest_set_flush,
    )
    # El repositorio serializa las transacciones de ingesta y del hilo de red.
    client = IngestClient(
        settings,
        handler=repository,
        events=repository,
        on_stopped=repository.close,
        batch_max=settings.ingest_batch_max,
    )
    return client, repository


def _build_client(settings: Settings, conninfo: str) -> IngestClient:
    return _build(settings, conninfo)[0]


def _leadership_event(
    repository: IngestRepository, event: str, settings: Settings, reason: str
) -> None:
    try:
        repository.connection_event(
            event,  # type: ignore[arg-type]
            reason,
            {"session_client_id": settings.mqtt_connect_client_id},
        )
    except Exception as error:
        _LOGGER.warning("No se pudo registrar %s (%s)", event, type(error).__name__)


def _run_exclusive(settings: Settings, conninfo: str) -> None:
    """Modo exclusivo (ADR-009): solo la réplica con el cerrojo conecta a MQTT."""
    client, repository = _build(settings, conninfo)
    # Keepalives TCP: un PostgreSQL caído rompe la conexión del cerrojo en segundos.
    lock_conninfo = make_conninfo(
        conninfo, keepalives=1, keepalives_idle=5, keepalives_interval=2, keepalives_count=3
    )
    lock = LeaderLock(
        lambda: psycopg.connect(lock_conninfo, autocommit=True),
        settings.mqtt_connect_client_id,
    )
    try:
        if not lock.try_acquire():
            _LOGGER.info(
                "Réplica en reserva: otra réplica tiene la sesión %s",
                settings.mqtt_connect_client_id,
            )
            _leadership_event(repository, "WORKER_STANDBY", settings, "LEADER_LOCK_HELD")
            interrupted = False

            def interrupt(_signum: int, _frame: FrameType | None) -> None:
                nonlocal interrupted
                interrupted = True

            previous_int = signal.signal(signal.SIGINT, interrupt)
            previous_term = signal.signal(signal.SIGTERM, interrupt)
            try:
                acquired = lock.acquire(lambda: interrupted)
            finally:
                signal.signal(signal.SIGINT, previous_int)
                signal.signal(signal.SIGTERM, previous_term)
            if not acquired:
                repository.close()
                return
        _LOGGER.info("Réplica activa en la sesión %s", settings.mqtt_connect_client_id)
        _leadership_event(repository, "WORKER_LEADER", settings, "LEADER_LOCK_ACQUIRED")
        # Si se pierde el cerrojo, otra réplica puede conectar con la misma sesión:
        # esta deja de ingerir y sale con error para que el orquestador la reinicie.
        lock.watch(client.abort)
        client.run_forever()
    finally:
        lock.release()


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
        if settings.mqtt_subscription_mode == "exclusive":
            _run_exclusive(settings, conninfo)
        else:
            _build_client(settings, conninfo).run_forever()
    except Exception as error:
        _LOGGER.error("El worker terminó con un error (%s)", type(error).__name__)
        return 1
    return 0
