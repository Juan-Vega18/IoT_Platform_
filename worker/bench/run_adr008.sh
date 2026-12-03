#!/usr/bin/env bash
# Campaña "antes/después" de ADR-008 (T2.8b). Desde worker/ con Docker y .venv:
#   bench/run_adr008.sh bench/reports/adr-008/despues
# Para el "antes" se ejecutó lo mismo en un worktree de main (dc8d6e1).
set -uo pipefail
cd "$(dirname "$0")/.."
OUT=${1:-bench/reports/adr-008/despues}; shift || true; EXTRA="$*"
PY=${PY:-.venv/bin/python}
mkdir -p "$OUT" bench/runs
C="--nodes 5 --rate-hz 1 --warmup-seconds 20 --tail-seconds 20 --duplicate-rate 0.02"
S="--scenario saturation --nodes 50 --rate-hz 20 --duration-seconds 60"
run() { local name=$1; shift; "$PY" -m bench "$@" $EXTRA --out "$OUT/$name.json" > "bench/runs/$name.log" 2>&1; echo "$name rc=$?"; }
# Capacidad: sola, para no competir por CPU.
run saturation-1-replica $S --replicas 1
run saturation-2-replicas $S --replicas 2
run broker-down-45s --scenario broker-down $C --outage-seconds 45 &
run broker-down-12s --scenario broker-down $C --outage-seconds 12 &
run broker-crash-45s --scenario broker-crash $C --outage-seconds 45 &
run worker-down-60s --scenario worker-down $C --outage-seconds 60 &
run db-down-60s --scenario db-down $C --outage-seconds 60 &
wait
run two-replicas-60s --scenario two-replicas $C --outage-seconds 60 --replicas 2 &
run node-reboot-offline-60s --scenario node-reboot-offline $C --outage-seconds 60 &
run all-nodes-offline-60s --scenario all-nodes-offline $C --outage-seconds 60 &
run classification --scenario classification --nodes 5 --rate-hz 2 --warmup-seconds 10 --tail-seconds 10 --duplicate-rate 0.05 &
run sustained-120s --scenario sustained --nodes 5 --rate-hz 1 --duration-seconds 120 --duplicate-rate 0.02 &
wait
run saturation-1-replica-r2 $S --replicas 1
run saturation-1-replica-r3 $S --replicas 1
run saturation-2-replicas-shared $S --replicas 2 --subscription-mode shared
"$PY" -m bench.summary "$OUT"
