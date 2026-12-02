"""python -m simulator"""

from __future__ import annotations

import logging
import signal
import sys

from simulator.config import Settings
from simulator.service import Service


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    service = Service(Settings.from_env())

    def _bye(*_: object) -> None:
        service.stop_all()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _bye)
    signal.signal(signal.SIGINT, _bye)
    service.run_forever()


if __name__ == "__main__":
    main()
