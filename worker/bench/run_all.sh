#!/usr/bin/env bash
# Campaña completa del banco de resiliencia (T2.8), tal como se ejecutó para
# docs/resultados/. Corre desde worker/ con Docker y .venv preparados:
#   bench/run_all.sh            # campaña completa (~70 min, en paralelo)
#   SHORT=1 bench/run_all.sh    # versión corta (~5 min)
set -uo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-.venv/bin/python}
OUT=${OUT:-bench/reports}
mkdir -p "$OUT" bench/runs
if [[ "${SHORT:-0}" == 1 ]]; then OUTAGE=15; DB=15; T1=60; WARM=5; REPS=1; else OUTAGE=300; DB=120; T1=3600; WARM=60; REPS=3; fi
C="--nodes 5 --rate-hz 1 --warmup-seconds $WARM --tail-seconds $WARM --duplicate-rate 0.02"
run() { local name=$1; shift; "$PY" -m bench "$@" --out "$OUT/$name.json" > "bench/runs/$name.log" 2>&1; echo "$name rc=$?"; }

# Capacidad: solas, para no competir por CPU.
run saturation-1-replica --scenario saturation --nodes 50 --rate-hz 20 --duration-seconds 60 --replicas 1
run saturation-2-replicas --scenario saturation --nodes 50 --rate-hz 20 --duration-seconds 60 --replicas 2

run T1-sustained-${T1}s --scenario sustained --nodes 5 --rate-hz 1 --duration-seconds "$T1" --duplicate-rate 0.02 &
for i in $(seq 1 "$REPS"); do
  run T2-node-offline-${OUTAGE}s-r$i --scenario node-offline $C --outage-seconds "$OUTAGE" --seed "$i" &
  run T3-all-nodes-offline-${OUTAGE}s-r$i --scenario all-nodes-offline $C --outage-seconds "$OUTAGE" --seed "$i" &
  run T4-node-reboot-offline-${OUTAGE}s-r$i --scenario node-reboot-offline $C --outage-seconds "$OUTAGE" --seed "$i" &
  run T5-worker-down-${OUTAGE}s-r$i --scenario worker-down $C --outage-seconds "$OUTAGE" --seed "$i" &
  run db-down-${DB}s-r$i --scenario db-down $C --outage-seconds "$DB" --seed "$i" &
done
run broker-down-${OUTAGE}s --scenario broker-down $C --outage-seconds "$OUTAGE" &
run broker-crash-${DB}s --scenario broker-crash $C --outage-seconds "$DB" &
run two-replicas-${DB}s --scenario two-replicas $C --outage-seconds "$DB" --replicas 2 &
run classification --scenario classification --nodes 5 --rate-hz 2 --warmup-seconds 10 --tail-seconds 10 --duplicate-rate 0.05 &
wait
"$PY" -m bench.summary "$OUT"
