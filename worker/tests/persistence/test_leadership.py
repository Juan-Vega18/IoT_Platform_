"""ADR-009: una sola réplica tiene el cerrojo de la sesión MQTT exclusiva."""

from threading import Event

import psycopg
import pytest

from worker.leadership import LeaderLock

pytestmark = pytest.mark.integration


def _lock(database_url, name="sesion-prueba"):
    return LeaderLock(
        lambda: psycopg.connect(database_url, autocommit=True), name,
        poll_seconds=0.05, check_seconds=0.05,
    )


def test_solo_una_replica_tiene_el_cerrojo(database_url):
    first, second = _lock(database_url), _lock(database_url)
    try:
        assert first.try_acquire()
        assert not second.try_acquire()
        assert _lock(database_url, "otra-sesion").try_acquire()
        first.release()
        assert second.acquire(lambda: False)
    finally:
        first.release()
        second.release()


def test_reserva_sale_si_se_detiene(database_url):
    first, second = _lock(database_url), _lock(database_url)
    try:
        assert first.try_acquire()
        stops = iter([False, False, True])
        assert not second.acquire(lambda: next(stops))
    finally:
        first.release()
        second.release()


def test_no_choca_con_cerrojos_por_nodo(database_url):
    # La ingesta usa pg_advisory_xact_lock(hashtextextended(nodo, 0)) (forma bigint).
    lock = _lock(database_url, "node-001")
    try:
        assert lock.try_acquire()
        with psycopg.connect(database_url) as conn:
            conn.execute("SET lock_timeout = '200ms'")
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('node-001', 0))")
    finally:
        lock.release()


def test_perder_la_conexion_avisa(database_url):
    lock = _lock(database_url)
    lost: list[str] = []
    done = Event()
    try:
        assert lock.try_acquire()
        pid = lock._conn.info.backend_pid
        lock.watch(lambda reason: (lost.append(reason), done.set()))
        with psycopg.connect(database_url, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
        assert done.wait(5)
        assert lost[0].startswith("LEADER_LOCK_LOST")
    finally:
        lock.release()
