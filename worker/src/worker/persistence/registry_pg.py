"""Catálogo de PostgreSQL para la validación del contrato."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from threading import Lock
from time import monotonic
from typing import Any

import psycopg

from worker.contract.registry import NodeInfo


class PgRegistry:
    """La fábrica entrega una conexión propia por consulta que falte en caché."""

    def __init__(
        self,
        conn_factory: Callable[[], psycopg.Connection],
        *,
        ttl_seconds: float = 5,
        reuse_connection: bool = False,
    ) -> None:
        self._connect = conn_factory
        # ADR-008: una conexión persistente (autocommit) en vez de una por consulta.
        self._reuse = reuse_connection
        self._conn: psycopg.Connection | None = None
        self._ttl = ttl_seconds
        self._expires = 0.0
        self._lock = Lock()
        self._nodes: dict[str, NodeInfo | None] = {}
        self._schemas: dict[tuple[str, int], Mapping[str, Any] | None] = {}

    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection]:
        if not self._reuse:
            with self._connect() as conn:
                yield conn
            return
        if self._conn is None or self._conn.closed:
            self._conn = self._connect()
            self._conn.autocommit = True
        try:
            yield self._conn
        except Exception:
            conn, self._conn = self._conn, None
            if conn is not None:
                conn.close()
            raise

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def invalidate(self) -> None:
        with self._lock:
            self._expires = 0.0

    def _expire(self) -> None:
        now = monotonic()
        if now >= self._expires:
            self._nodes.clear()
            self._schemas.clear()
            self._expires = now + self._ttl

    def get_node(self, node_id: str) -> NodeInfo | None:
        with self._lock:
            self._expire()
            if node_id not in self._nodes:
                with self._connection() as conn:
                    row = conn.execute(
                        """SELECT node_id, tenant_id, device_type_id, device_type_version, status
                           FROM nodes WHERE node_id = %s""",
                        (node_id,),
                    ).fetchone()
                self._nodes[node_id] = NodeInfo(*row) if row is not None else None
            return self._nodes[node_id]

    def get_data_schema(self, device_type_id: str, version: int) -> Mapping[str, Any] | None:
        key = (device_type_id, version)
        with self._lock:
            self._expire()
            if key not in self._schemas:
                with self._connection() as conn:
                    row = conn.execute(
                        """SELECT data_schema FROM device_types
                           WHERE device_type_id = %s AND version = %s""",
                        key,
                    ).fetchone()
                self._schemas[key] = row[0] if row is not None else None
            return self._schemas[key]
