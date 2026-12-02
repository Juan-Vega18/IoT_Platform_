"""Persistencia de prueba y sincronización con el broker."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from threading import Event

from worker.mqtt.client import IngestClient
from worker.mqtt.types import ReceivedMessage


class SqliteHandler:
    def __init__(self, path: Path, *, delay: float = 0.0) -> None:
        self.path = path
        self.delay = delay
        self.down = Event()
        self.failed = Event()
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS observations (
                    node_id TEXT NOT NULL,
                    boot_counter INTEGER NOT NULL,
                    sample_sequence INTEGER NOT NULL,
                    payload BLOB NOT NULL,
                    UNIQUE(node_id, boot_counter, sample_sequence)
                );
                CREATE TABLE IF NOT EXISTS receptions (receiver_id TEXT NOT NULL);
            """)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def handle(self, msg: ReceivedMessage) -> None:
        if self.delay:
            time.sleep(self.delay)
        if self.down.is_set():
            self.failed.set()
            raise sqlite3.OperationalError("Corte simulado de la base de datos")
        data = json.loads(msg.payload)
        with closing(self.connect()) as db:
            db.execute(
                "INSERT OR IGNORE INTO observations VALUES (?, ?, ?, ?)",
                (data["node_id"], data["boot_counter"], data["sample_sequence"], msg.payload),
            )
            db.execute("INSERT INTO receptions VALUES (?)", (msg.receiver_id,))
            db.commit()

    def count(self) -> int:
        with closing(self.connect()) as db:
            return db.execute("SELECT count(*) FROM observations").fetchone()[0]

    def identities(self) -> set[tuple[str, int, int]]:
        with closing(self.connect()) as db:
            return set(
                db.execute("SELECT node_id, boot_counter, sample_sequence FROM observations")
            )

    def receptions(self) -> dict[str, int]:
        with closing(self.connect()) as db:
            return dict(db.execute("SELECT receiver_id, count(*) FROM receptions GROUP BY 1"))


def on_subscribed(ingest: IngestClient, ready: Callable[[], None]) -> None:
    downstream = ingest._events

    class Events:
        def connection_event(self, event_type, reason_code, details):
            if event_type == "WORKER_CONNECTED":
                ready()
            if downstream is not None:
                downstream.connection_event(event_type, reason_code, details)

    ingest._events = Events()


def wait_for(condition: Callable[[], bool], description: str, *, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise AssertionError(f"Tiempo agotado esperando {description}")
        time.sleep(0.02)
