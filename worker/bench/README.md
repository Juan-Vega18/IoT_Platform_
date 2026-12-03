# Banco de resiliencia v1 (T2.8)

Comprueba que el worker no pierde ni duplica observaciones cuando fallan el
worker, PostgreSQL, el broker o los nodos. Reproduce las pruebas T1-T5 del
paper E-NOSE (que perdió 339 muestras con el backend caído 5 min) y añade
escenarios nuevos. El informe JSON es la función de aptitud de las variantes 🧬
(`docs/plan/FASE-2-TAREAS.md`).

## Cómo funciona

1. Cada ejecución levanta **su propio** PostgreSQL 16 y Mosquitto 2
   (`bench/docker-compose.bench.yml`, puertos libres al azar), aplica
   `alembic upgrade head` y da de alta un tenant aleatorio con
   `scripts/seed_catalog.py`. Varias ejecuciones pueden ir en paralelo.
2. Arranca el worker real (`python -m worker`) como subproceso con
   `MQTT_TENANT_FILTER=<tenant>` y espera su `WORKER_CONNECTED` (SUBACK QoS 1).
3. Arranca N nodos simulados (`bench/simulator.py`) que cumplen ADR-003:
   `boot_counter` persistido y subido antes de publicar, `sample_sequence`
   desde 0, `time.source` NTP / ESTIMATED / NONE, QoS 1, backlog en memoria y
   archivo que solo se borra con el PUBACK, reenvío como `BACKLOG` y, si se
   pide, reenvíos duplicados tras el PUBACK (`--duplicate-rate`).
4. Provoca el fallo del escenario, deja de muestrear, espera a que los nodos
   vacíen su backlog y a que el worker deje de guardar.
5. Compara cada identidad `(node_id, boot_counter, sample_sequence)` tomada
   con `observations`, y **vuelve a clasificar** cada mensaje aceptado con un
   oráculo independiente de ADR-004 §4 en el orden en que se guardó.

## Escenarios

| Escenario | Paper | Fallo |
|---|---|---|
| `sustained` | T1 | Línea base LIVE |
| `node-offline` | T2 | Un nodo sin red `--outage-seconds` |
| `all-nodes-offline` | T3 | Todos los nodos sin red |
| `node-reboot-offline` | T4 | Un nodo sin red se reinicia a mitad del corte; otro se reinicia en línea |
| `worker-down` | T5 | SIGKILL al worker y rearranque con el mismo client ID |
| `db-down` | — | `docker compose pause postgres` |
| `broker-down` | — | Parada ordenada de Mosquitto |
| `broker-crash` | — | SIGKILL a Mosquitto |
| `two-replicas` | — | Dos réplicas (activa y reserva en modo exclusivo, o ambas en `$share`); la primera muere y vuelve |
| `burst` | — | Todos acumulan y vuelven a la vez (ráfaga de backlog) |
| `classification` | — | Inyecta GAP, OUT_OF_ORDER, DUPLICATED, IDENTITY_CONFLICT y un reinicio |
| `saturation` | — | Carga ofrecida mayor que la capacidad; mide msg/s por réplica |

## Modo de suscripción (ADR-008)

`--subscription-mode exclusive` (por defecto) arranca el worker con
`MQTT_SUBSCRIPTION_MODE=exclusive`: suscripción normal y una sola réplica
activa; con `--replicas 2` la segunda espera en reserva y toma la sesión si la
primera cae. `--subscription-mode shared` reproduce el worker anterior con
`$share` (útil para comparar; pierde mensajes si Mosquitto se reinicia). Las
variables `INGEST_*` del entorno pasan tal cual al worker, así se comparan
variantes de capacidad.

El banco usa una ventana de 100 mensajes sin confirmar. Para medir si una
ventana mayor ayuda, ejecuta `saturation` con `BENCH_MQTT_MAX_INFLIGHT=200`.
El banco guarda la configuración de Mosquitto de esa variante en su propio
directorio de ejecución. En `compete_variants.sh` las tres últimas columnas
opcionales son `set_flush`, `ack_chunk` y `broker_inflight`.

## Uso

Desde `worker/`, con Docker y el entorno de `TESTING.md`:

```bash
.venv/bin/python -m bench --scenario worker-down --nodes 5 --rate-hz 1 \
    --outage-seconds 300 --out bench/reports/worker-down.json
.venv/bin/python -m bench --scenario saturation --nodes 50 --rate-hz 20 \
    --duration-seconds 60 --replicas 2 --out bench/reports/sat-2.json
.venv/bin/pytest tests/bench -m integration     # escenarios cortos (~2 min)
```

La salida es 0 si el veredicto es `PASS`. Los registros por ejecución
(log del worker, estado y backlog de cada nodo, `samples.jsonl` con cada
muestra, sus publicaciones y su PUBACK) quedan en `bench/runs/` (ignorado por
Git).

## Informe

Campos principales: `expected_identities`, `stored_observations`,
`missing_count` y `missing`, `missing_detail` (cuántas faltantes tuvieron
PUBACK del broker), `raw_classifications` frente a `oracle_classifications`,
`classification_mismatch_count`, `duplicates_raw`, `identity_conflicts`,
`rejected`, `gaps_now` (vista `missing_sequences`), `latency_ms`
(publicación LIVE → `persisted_at`, publicación → `server_received_at`,
recepción → `persisted_at`, y toma → `persisted_at` para BACKLOG),
`throughput_msg_s`, `drain_throughput_msg_s`, `timeline` y `checks`.

`verdict` es `PASS` solo si: 0 faltantes, 0 inesperadas, clasificación igual
al oráculo, 0 `IDENTITY_CONFLICT` no inyectados, 0 rechazos, 0 huecos en
`missing_sequences` y, en `db-down`, ninguna fila con `persisted_at` dentro
del corte.

Las latencias usan el reloj del anfitrión (nodos) y el de PostgreSQL
(`persisted_at`); en el banco ambos son el mismo núcleo.
