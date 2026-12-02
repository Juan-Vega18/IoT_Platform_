"""El catálogo conserva aciertos y ausencias hasta caducidad o invalidación."""

import psycopg
import pytest

from worker.contract.registry import NodeInfo
from worker.contract.schemas import bundled_device_type_schemas
from worker.persistence.registry_pg import PgRegistry

pytestmark = pytest.mark.integration


def test_cache_y_caducidad(db, worker_dsn, monkeypatch):
    now = 10
    monkeypatch.setattr("worker.persistence.registry_pg.monotonic", lambda: now)
    connections = []

    def connect():
        conn = psycopg.connect(worker_dsn)
        connections.append(conn)
        return conn

    registry = PgRegistry(connect, ttl_seconds=5)
    node = NodeInfo("node-001", "lab-a", "generic-env", 1, "active")
    schema = bundled_device_type_schemas()["generic-env", 1]
    for _ in range(2):
        assert registry.get_node("node-001") == node
        assert registry.get_node("absent") is None
        assert registry.get_data_schema("generic-env", 1) == schema
        assert registry.get_data_schema("generic-env", 2) is None
    assert len(connections) == 4
    db.execute("UPDATE nodes SET status = 'retired' WHERE node_id = 'node-001'")
    try:
        now += 4
        assert registry.get_node("node-001") == node
        now += 1
        assert registry.get_node("node-001").status == "retired"
    finally:
        db.execute("UPDATE nodes SET status = 'active' WHERE node_id = 'node-001'")
    registry.invalidate()
    assert registry.get_node("node-001") == node
    assert registry.get_data_schema("generic-env", 1) == schema
    assert len(connections) == 7
    assert all(conn.closed for conn in connections)
