#!/usr/bin/env bash
# Competencia de variantes de capacidad (ADR-009): el escenario saturation es la
# función de aptitud. Cada línea de la lista: nombre lote diferir solape réplicas
# modo combinar clasificar_lote reusar_conexión pipeline [set_flush [ack_chunk
# [broker_inflight]]]. Si se omiten, las variantes anteriores conservan su perfil.
# Desde worker/:
#   bench/compete_variants.sh bench/reports/adr-009/variantes/variantes.txt
cd "$(dirname "$0")/.."
OUT=${OUT:-bench/reports/adr-009/variantes}; mkdir -p "$OUT" bench/runs
while read -r name batch defer chunk reps mode combine classify reuse pipe set_flush ack_chunk broker_inflight; do
  [ -z "$name" ] && continue
  INGEST_BATCH_MAX=$batch INGEST_DEFER_WRITES=$defer INGEST_OVERLAP_CHUNK=$chunk \
  INGEST_COMBINE_INSERTS=${combine:-false} INGEST_BATCH_CLASSIFY=${classify:-false} \
  INGEST_REGISTRY_REUSE_CONNECTION=${reuse:-false} INGEST_PIPELINE=${pipe:-false} \
  INGEST_SET_FLUSH=${set_flush:-false} INGEST_ACK_CHUNK=${ack_chunk:-0} \
  BENCH_MQTT_MAX_INFLIGHT=${broker_inflight:-${BENCH_MQTT_MAX_INFLIGHT:-}} \
    .venv/bin/python -m bench --scenario saturation --nodes 50 --rate-hz 20 --duration-seconds 60 \
    --replicas "$reps" --subscription-mode "$mode" --out "$OUT/$name.json" > "bench/runs/$name.log" 2>&1
  python3 -c "import json;r=json.load(open('$OUT/$name.json'));print('$name',r['verdict'],r['missing_count'],r['classification_mismatch_count'],r['drain_throughput_msg_s'])"
done < "${1:-/dev/stdin}"
