"""Ejecuta una réplica real para la prueba de SIGKILL."""

from __future__ import annotations

import sys
from pathlib import Path

from tests.mqtt.support import SqliteHandler, on_subscribed
from worker.config import Settings
from worker.mqtt.client import IngestClient


def main() -> None:
    database, ready, delay = sys.argv[1:]
    settings = Settings.model_validate_json(sys.stdin.read())
    handler = SqliteHandler(Path(database), delay=float(delay))
    ingest = IngestClient(settings, handler)
    on_subscribed(ingest, Path(ready).touch)
    ingest.run_forever()


if __name__ == "__main__":
    main()
