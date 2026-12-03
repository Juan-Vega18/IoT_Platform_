"""Una sola réplica activa por sesión MQTT exclusiva (ADR-009).

En modo exclusivo todas las réplicas comparten el client ID MQTT para heredar
la sesión persistente (y su cola) de la réplica que cae. Dos conexiones con el
mismo client ID se expulsan entre sí, así que solo conecta la réplica que tiene
un cerrojo de sesión de PostgreSQL (``pg_try_advisory_lock``). El resto espera
en reserva. PostgreSQL libera el cerrojo cuando se cierra la conexión que lo
tiene, también si el proceso muere con SIGKILL.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from threading import Event, Thread

import psycopg

logger = logging.getLogger(__name__)

# Espacio de claves (int4, int4): no se solapa con los cerrojos por nodo de la
# ingesta, que usan la forma bigint (pg_advisory_xact_lock(hashtextextended(...))).
_LOCK_CLASS = 20261202


class LeaderLock:
    """Cerrojo de líder sobre una conexión dedicada de PostgreSQL."""

    def __init__(
        self,
        connect: Callable[[], psycopg.Connection],
        name: str,
        *,
        poll_seconds: float = 0.5,
        check_seconds: float = 1.0,
    ) -> None:
        self._connect = connect
        self._name = name
        self._poll = poll_seconds
        self._check = check_seconds
        self._conn: psycopg.Connection | None = None
        self._released = Event()

    def try_acquire(self) -> bool:
        """Intenta tomar el cerrojo una vez. Los fallos de conexión cuentan como no."""
        try:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
            row = self._conn.execute(
                "SELECT pg_try_advisory_lock(%s, hashtext(%s))", (_LOCK_CLASS, self._name)
            ).fetchone()
        except psycopg.Error as error:
            logger.warning("No se pudo pedir el cerrojo de líder (%s)", type(error).__name__)
            self._close()
            return False
        return bool(row and row[0])

    def acquire(self, should_stop: Callable[[], bool]) -> bool:
        """Espera el cerrojo hasta tenerlo (True) o hasta que should_stop() (False)."""
        while not should_stop():
            if self.try_acquire():
                return True
            if self._released.wait(self._poll):
                return False
        return False

    def watch(self, on_lost: Callable[[str], None]) -> None:
        """Comprueba la conexión del cerrojo y llama a on_lost si se rompe.

        Si PostgreSQL está congelado la consulta espera sin fallar: nadie puede
        tomar el cerrojo mientras tanto, así que seguir activo es correcto.
        """

        def loop() -> None:
            while not self._released.wait(self._check):
                conn = self._conn
                if conn is None:
                    return
                try:
                    conn.execute("SELECT 1")
                except psycopg.Error as error:
                    if not self._released.is_set():
                        on_lost(f"LEADER_LOCK_LOST:{type(error).__name__}")
                    return

        Thread(target=loop, name="leader-lock", daemon=True).start()

    def release(self) -> None:
        self._released.set()
        self._close()

    def _close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            with contextlib.suppress(psycopg.Error):
                conn.close()
