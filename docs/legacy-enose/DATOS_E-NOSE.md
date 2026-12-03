# Dónde están los datos reales de E-NOSE y cómo llegaban

Complementa [`ANALISIS_CODIGO_E-NOSE.md`](ANALISIS_CODIGO_E-NOSE.md) (que describe el código)
con lo que se encontró **en los datos**. Revisado el 2026-12-02 en el Mac de J, en solo
lectura; nada de la carpeta original se modificó.

## 1. Inventario

| Lugar (`~/Documents/ChatGPT/…`) | Qué hay | ¿Sirve como fuente? |
|---|---|---|
| `E_NOSE_BACKUPS/enose-20261001T195026Z.dump` | `pg_dump` en formato custom de la base `enose` completa (PostgreSQL 18.4, 4,4 MB), con `.manifest.json` (SHA-256 `281f0053…af9d14d`, recuentos por tabla) | **Sí, es la fuente.** Su SHA-256 coincide con el manifiesto |
| `E_NOSE_BACKUPS/node-002-export-20261001/` | CSV (`COPY … CSV HEADER`) de las filas de `node-002` que se borraron de la base viva justo después del volcado, con `SHA256SUMS` (verificados: OK) | Redundante: esas filas ya están en el volcado |
| `E_NOSE_SERVER_CODE/results/resilience/T*/raw/*.csv` y `metrics.json` | Detalle de las campañas T1–T5 del paper (recepciones y mediciones por ventana de prueba) | No: son resultados de experimentos derivados de la base |
| `E_NOSE_EXPERIMENT_HARNESS/results/*` | Logs de las pruebas de resiliencia; **15 contienen el token del bot de Telegram** | No. Excluidos por completo |
| `E_NOSE_ANALYSIS/` | Solo un entorno virtual | No |

La base viva estaba en Azure; no hace falta acceder a ella porque el volcado del
2026-10-01 es completo (ver §4). Para una copia más reciente habría que repetir el volcado
en Azure con `pg_dump -Fc` desde una máquina con acceso a esa base.

## 2. Contenido del volcado

| Tabla | Filas | Qué es |
|---|---|---|
| `nodes` | 5 | Estado actual por nodo (`last_payload`, último `boot_counter`/`sample_sequence`) |
| `measurements` | 14 079 | Una fila por observación única `(node_id, boot_counter, sample_sequence)` |
| `message_instances` | 18 628 | **Cada recepción MQTT**, duplicados incluidos, con `ingestion_status` y la medición canónica |
| `events` | 5 116 | `DUPLICATE_MESSAGE` 4 549, `NODE_DISCONNECTED` 171, `NODE_LIVE` 143, `NODE_BACKLOG` 119, `SENSOR_DISCONNECTED` 61, `SENSOR_CONNECTED` 52, `SAMPLE_SEQUENCE_GAP` 20, `OUT_OF_ORDER_MESSAGE` 1 |
| `schema_migrations` | 1 | Versión 1, aplicada el 2026-08-19 |

| Nodo | Mediciones | Arranques | Desde (UTC) | Hasta (UTC) |
|---|---|---|---|---|
| node-001 | 13 132 | 95 | 2026-08-11 23:25 | 2026-09-23 01:01 |
| node-002 | 121 | 4 | 2026-08-12 01:10 | 2026-10-01 19:39 |
| node-003 | 573 | 37 | 2026-09-28 04:30 | 2026-09-30 23:15 |
| node-004 | 165 | 17 | 2026-09-30 23:05 | 2026-10-01 00:04 |
| node-005 | 88 | 11 | 2026-10-01 00:12 | 2026-10-01 01:12 |

Estados de recepción en `message_instances`: `accepted` 14 058, `duplicated` 4 549,
`sequence_gap` 20, `out_of_order` 1.

## 3. Cómo llegaba cada mensaje (esquema real observado)

Topic `enose/{node_id}/telemetry`. Las 18 628 recepciones tienen `schema_version = "1.0.0"`,
`message_type = "telemetry"` y firmware `0.1.0`. Payload de 2,3–3,8 KB con estas secciones:

| Sección | Campos | Observado en los datos |
|---|---|---|
| `node` | `id`, `alias`, `firmware`, `boot_counter`, `reset_reason` | `id` y contadores siempre coinciden con las columnas |
| `sampling` | `sample_sequence`, `sample_period_ms`, `sample_rate_hz` | 5 000 ms / 0,2 Hz |
| `time` | `timestamp_utc`, `unix_epoch_s`, `ntp_synced`, `uptime_ms`, `clock_drift_ms`, `last_sync_epoch_s` | Sin NTP (4 950): `timestamp_utc = ""` y `unix_epoch_s = 0`. Con NTP (13 678): marca en segundos enteros |
| `delivery` | `type` | `LIVE` 6 290, `BACKLOG` 10 370; **ausente en 1 968** (firmware de agosto) |
| `mq` | `[{name, type, channel, vout_v, vref_v, rs_ohms, rl_ohms}]` | node-001: MQ31, MQ32 (MQ-3) y MQ135; nodos 003–005: MQ3, MQ135, MQ9 |
| `adc` | `device` (ADS1115), `i2c_address`, `resolution_bits`, `channels[]` | A0 = `VIN_REFERENCE`, A1–A3 = sensores MQ |
| `environment` | `bme280`, `bmp280` (con `raw` y `calibration`), `ds18b20[]` (`rom`, `gpio`, `linked_mq`, `temperature_c`) | Una sonda DS18B20 por sensor MQ |
| `device_health` | heap, CPU, flash, `storage_*`, `wifi_connected`, `mqtt_connected` | |
| `connectivity` | `wifi` (**ssid, bssid, mac, ip**, rssi, canal) y `mqtt` | Datos de red personales: se seudonimizan al exportar |

Columnas que añadía el servidor: `server_received_at` (timestamptz), `device_timestamp`
(extraído de `timestamp_utc`), `topic`, y en `message_instances` `ingestion_status`,
`canonical_measurement_id` y `details`. El `payload` es JSONB: PostgreSQL lo reordena, así
que **los bytes MQTT originales no se conservaron** (ya señalado en el análisis del código);
lo más cercano al crudo es `payload::text`.

## 4. Hallazgos al pasar los datos por la plataforma nueva

Detalle y tabla completa en [`importadores/enose/README.md`](../../importadores/enose/README.md).

- **106 recepciones de `node-001` arranque 0 son mediciones distintas con la misma
  identidad** (el `boot_counter` aún no se guardaba en NVS). E-NOSE las clasificó como
  `duplicated` y descartó su contenido; la huella de ADR-003 §6 las marca
  `IDENTITY_CONFLICT` y las conserva.
- E-NOSE no detectaba huecos al **inicio** de un arranque (primera muestra recibida ≠ 0).
- Los 4 duplicados que solo difieren en `delivery` (`LIVE` y su reenvío `BACKLOG`) son
  reenvíos legítimos: con `delivery` fuera de la huella siguen siendo `DUPLICATED`.
