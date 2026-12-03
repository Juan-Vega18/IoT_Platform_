"""CLI del banco de resiliencia.

    python -m bench --scenario worker-down --nodes 5 --rate-hz 1 \
        --outage-seconds 300 --out bench/reports/worker-down.json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from bench.scenarios import SCENARIOS, Params, run


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bench", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", required=True, choices=sorted(SCENARIOS))
    parser.add_argument("--nodes", type=int, default=3)
    parser.add_argument("--rate-hz", type=float, default=2.0)
    parser.add_argument("--outage-seconds", type=float, default=30.0)
    parser.add_argument("--warmup-seconds", type=float, default=10.0)
    parser.add_argument("--tail-seconds", type=float, default=10.0)
    parser.add_argument("--duration-seconds", type=float, default=60.0,
                        help="Duración total de 'sustained'.")
    parser.add_argument("--duplicate-rate", type=float, default=0.0,
                        help="Fracción de muestras que el nodo reenvía tras el PUBACK.")
    parser.add_argument("--replicas", type=int, default=1,
                        help="Réplicas del worker (en $share o en reserva, según el modo).")
    parser.add_argument("--subscription-mode", choices=["exclusive", "shared"],
                        default="exclusive",
                        help="Modo de suscripción del worker (ADR-009).")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--drain-timeout", type=float, default=900.0)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--artifacts-dir", type=Path, default=Path("bench/runs"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    params = Params(
        nodes=args.nodes, rate_hz=args.rate_hz, outage_seconds=args.outage_seconds,
        warmup_seconds=args.warmup_seconds, tail_seconds=args.tail_seconds,
        duration_seconds=args.duration_seconds, duplicate_rate=args.duplicate_rate,
        replicas=args.replicas, seed=args.seed, drain_timeout=args.drain_timeout,
        subscription_mode=args.subscription_mode,
    )
    report = run(args.scenario, params, args.out, args.artifacts_dir)
    summary = {k: report[k] for k in ("scenario", "verdict", "expected_identities",
                                      "stored_observations", "missing_count",
                                      "classification_mismatch_count", "identity_conflicts",
                                      "duplicates_raw", "throughput_msg_s")}
    summary["latency_live_p99_ms"] = report["latency_ms"]["live_publish_to_persisted"]["p99"]
    failed = [name for name, ok in report["checks"].items() if not ok]
    summary["failed_checks"] = failed
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
