"""Tabla Markdown con el resumen de los informes JSON de un directorio.

    python -m bench.summary bench/reports
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _ms(value: Any) -> str:
    if value is None:
        return "—"
    return f"{value / 1000:.1f} s" if value >= 10_000 else f"{value:.0f} ms"


def table(directory: Path) -> str:
    rows = [
        "| Informe | Paper | Veredicto | Tomadas | Guardadas | Perdidas | Clasif. ≠ oráculo "
        "| Duplicados | Conflictos | LIVE p50 / p99 | BACKLOG máx | msg/s vaciado |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---:|",
    ]
    for path in sorted(directory.glob("*.json")):
        r = json.loads(path.read_text())
        live = r["latency_ms"]["live_publish_to_persisted"]
        backlog = r["latency_ms"]["backlog_taken_to_persisted"]
        rows.append(
            f"| {path.stem} | {r.get('paper_equivalent') or '—'} | {r['verdict']} "
            f"| {r['expected_identities']} | {r['stored_observations']} | {r['missing_count']} "
            f"| {r['classification_mismatch_count']} | {r['duplicates_raw']} "
            f"| {r['identity_conflicts']} | {_ms(live['p50'])} / {_ms(live['p99'])} "
            f"| {_ms(backlog['max'])} | {r.get('drain_throughput_msg_s') or '—'} |"
        )
    return "\n".join(rows)


def main() -> int:
    print(table(Path(sys.argv[1] if len(sys.argv) > 1 else "bench/reports")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
