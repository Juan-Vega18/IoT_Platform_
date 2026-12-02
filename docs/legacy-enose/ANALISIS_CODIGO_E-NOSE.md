# Análisis del código real del servidor E-NOSE

> **Fecha:** 2026-12-02. **Código revisado (solo lectura):** `/Users/juanvega/Documents/ChatGPT/E_NOSE_SERVER_CODE` (versión más reciente; hay una copia más vieja en `PAPER_AGENTS_MERGE/E_NOSE_SERVER_CODE`, del 2026-08-19). Para el lado del nodo se consultó `E_NOSE_DEV_CODE` (firmware ESP32).
>
> **Límites de la revisión:** no se ejecutaron los tests (el `.venv` es de macOS y no corre en la VM de revisión). El repositorio git de `E_NOSE_SERVER_CODE` **no tiene ningún commit** (`main` vacío): no hay historial versionado del servidor.
>
> Complementa a `RESUMEN_PROYECTO_PREVIO.md`, que ya incorpora las correcciones de la sección 1.

---

## 1. Verificación de los puntos marcados en el resumen

| # | Afirmación del resumen | Resultado | Evidencia en el código |
|---|---|---|---|
| 1 | El backend se suscribe con **QoS 0 y clean session** | **Confirmado** | `hivemq_api/client.py`, `_on_connect`: `client.subscribe(self.settings.mqtt_topic)` sin argumento `qos` (paho usa 0). `mqtt.Client(CallbackAPIVersion.VERSION2, client_id=...)` sin `clean_session` ni `protocol`: MQTT 3.1.1 con `clean_session=True`. |
| 1b | (nuevo) Aunque se pidiera QoS 1, el ACK al broker saldría antes de persistir | **Hallazgo adicional** | `_on_message` solo agenda la corrutina con `asyncio.run_coroutine_threadsafe(...)` y retorna; paho enviaría el PUBACK al retornar. Para cerrar la brecha hace falta `manual_ack_set(True)` y `client.ack(mid, qos)` **después** del commit. |
| 2 | Estructura de `src/enose_server/` | **Confirmado** | Existen todos los archivos declarados. El frontend real son `index.html`, `node-history.html`, `eventos.html` y `colombia.geojson`. |
| 3 | `repository/postgres.py`: DDL, migraciones 1 y 2, `save()` transaccional, UPSERT de `nodes` | **Confirmado** | Ver secciones 2 y 5. |
| 4 | `models/telemetry.py` con `extra="allow"` | **Confirmado**, con matiz | Todas las secciones son **obligatorias** salvo `delivery`. Ver sección 4. |
| 5 | `config.py`: guardas de producción | **Confirmado** | Producción exige `DATABASE_ENABLED=true`, client ID distinto del de desarrollo, `DATABASE_URL` con usuario y contraseña, y `sslmode=verify-full`/`verify-ca` si la BD es remota. `load_settings()` no imprime valores. |
| 6 | `main.py`: PG antes que MQTT; `broadcast_events()` | **Confirmado** | `lifespan`: `repository.start()` → `telegram_notifier.start()` → `mqtt_client.start()` → monitor de silencio. WS y Telegram se emiten después de `save()` (tras el commit). |
| 7 | `sensor_events.py`: taxonomía | **Confirmado** | En tiempo real: `NODE_LIVE`, `NODE_BACKLOG`, `NODE_DISCONNECTED`, `SENSOR_CONNECTED`, `SENSOR_DISCONNECTED`. Además, en BD: `DUPLICATE_MESSAGE`, `SAMPLE_SEQUENCE_GAP`, `OUT_OF_ORDER_MESSAGE` (no se envían por WS). |
| 8 | API declarada | **Difiere** | **No existe** `GET /api/nodes/{id}/events`. Sí existen, sin estar en el resumen: `GET /api/frontend-config` y `GET /api/city-weather/{node_id}` (clima externo con caché de 10 min). Ver sección 6. |
| 9 | Tests: 67 passed, 3 skipped | **No verificable aquí** | Hay 68 funciones `test_` (api 25, deployment_hardening 23, resilience_analysis 11, postgres_tools 6, postgres_integration 3). No se ejecutaron. |
| 10 | `test_health` usa el `.env` real | **Confirmado** | `tests/test_api.py::test_health` importa `enose_server.main`, que carga `settings` desde `.env` (hoy con `MQTT_ENABLED=true` y `DATABASE_ENABLED=true`): el test toca la BD y el broker reales. |
| 11 | Token de Telegram en logs | **Mitigado en código, pero filtrado** | `main.py` sube `httpx`/`httpcore` a WARNING. Sin embargo, **15 logs** en `E_NOSE_EXPERIMENT_HARNESS/results/server-*.log` contienen la URL con el token. **Hay que rotar el token** y borrar o sanear esos logs. |
| 12 | Desconexiones MQTT del servidor no se persisten | **Confirmado** | `_on_disconnect` solo actualiza contadores en memoria y escribe un warning. |
| 13 | Concurrencia por nodo sin `pg_advisory_xact_lock` | **Confirmado** | No hay lock. Además, cada mensaje se agenda como corrutina independiente y el pool permite 5 conexiones, así que dos mensajes del mismo nodo **pueden** clasificarse en paralelo leyendo la misma "última secuencia". |
| 14 | Secretos fuera del repo | **Confirmado** | `.env` (con credenciales reales) está en `.gitignore` y `.dockerignore`; `.env.example` no tiene valores. |
| 15 | "El payload original se guarda intacto en JSONB" | **Difiere** | Se guarda `message.payload.model_dump(mode="json")`, es decir, el JSON **re-serializado por Pydantic**, no los bytes recibidos. Las fechas se normalizan y los campos extra se conservan, pero no es una copia byte a byte. |
| 16 | Mensajes inválidos se conservan ("preserve first") | **Difiere** | JSON inválido o que no pasa Pydantic se **descarta**: solo se cuenta (`invalid_messages`) y se loguea. No queda en la BD. |

---

## 2. Esquema real de la base de datos

Se crea con `CREATE TABLE IF NOT EXISTS` al arrancar (`SCHEMA` en `repository/postgres.py`), seguido de las migraciones. Todo ocurre en una transacción.

### `nodes` (proyección del estado actual)
| Columna | Tipo | Notas |
|---|---|---|
| `node_id` | TEXT PK | Sale de `payload.node.id`, no del topic. |
| `last_seen_at` | TIMESTAMPTZ NOT NULL | `GREATEST` con cada recepción persistida (liveness). |
| `last_boot_counter` | INTEGER NOT NULL | |
| `last_sample_sequence` | BIGINT NOT NULL | |
| `last_payload` | JSONB NOT NULL | |

### `measurements` (fuente de verdad, una fila por observación)
| Columna | Tipo | Notas |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `node_id` | TEXT NOT NULL | |
| `boot_counter` | INTEGER NOT NULL | El firmware lo emite como `uint64`; INTEGER basta en la práctica. |
| `sample_sequence` | BIGINT NOT NULL | |
| `device_timestamp` | TIMESTAMPTZ | Nullable desde la migración 1. |
| `server_received_at` | TIMESTAMPTZ NOT NULL | Hora de llegada al callback MQTT. |
| `topic` | TEXT NOT NULL | |
| `payload` | JSONB NOT NULL | Payload re-serializado por Pydantic. |
| `persisted_at` | TIMESTAMPTZ DEFAULT `clock_timestamp()` | Migración 2; NULL en filas previas. |

Restricción `UNIQUE (node_id, boot_counter, sample_sequence)`. Índice `measurements_node_time_idx (node_id, device_timestamp DESC)`.

### `message_instances` (auditoría: cada recepción, duplicados incluidos)
Mismas columnas de identidad, tiempo, topic y payload que `measurements` (sin `persisted_at`), más:
- `ingestion_status` TEXT con `CHECK IN ('accepted','duplicated','sequence_gap','out_of_order')`
- `canonical_measurement_id` BIGINT `REFERENCES measurements(id)`
- `details` JSONB (rango del gap, o `receiver` = client ID que recibió).

Índices: `(node_id, server_received_at DESC)` y `(ingestion_status, server_received_at DESC)`.

### `events`
`id` BIGSERIAL, `node_id` TEXT (nullable), `event_type` TEXT, `occurred_at` TIMESTAMPTZ DEFAULT now(), `details` JSONB. Índice `(node_id, occurred_at DESC)`. No hay índice por `event_type`, aunque `/api/events` y la lógica de estado filtran por él.

### `schema_migrations`
`version` INTEGER PK, `applied_at` TIMESTAMPTZ.

### Migraciones (diccionario `SCHEMA_MIGRATIONS`)
| Versión | Sentencias |
|---|---|
| 1 | `ALTER TABLE measurements ALTER COLUMN device_timestamp DROP NOT NULL`; igual en `message_instances`. |
| 2 | `ALTER TABLE measurements ADD COLUMN IF NOT EXISTS persisted_at TIMESTAMPTZ`; luego `SET DEFAULT clock_timestamp()` (dos pasos para que las filas viejas queden NULL). |

Mecanismo: lee las versiones aplicadas, ejecuta en orden las que faltan y registra cada una. No hay herramienta tipo Alembic ni migraciones hacia atrás. Las tablas nuevas se crean con el DDL base, no como migración.

**Costo de almacenamiento:** el payload completo se guarda **dos veces** (en `measurements` y en `message_instances`) y una tercera vez como `last_payload`.

---

## 3. Topics MQTT

| Lado | Topic | QoS | Notas |
|---|---|---|---|
| Firmware publica | `enose/{node_id}/telemetry` (p. ej. `enose/node-004/telemetry`) | 1, `retain=false` | `kPublishQos = 1` en `mqtt/mqtt_client.cpp`. El client ID del nodo es su alias (`NODE_04`). |
| Firmware define, sin uso en el servidor | `enose/{node_id}/configuration`, `enose/{node_id}/status` | — | El servidor no se suscribe a ellos. |
| Servidor se suscribe | `MQTT_TOPIC`: `enose/+/telemetry` en `.env` y `.env.example` | **0** (por defecto de paho) | El valor por defecto en `config.py` es `enose/node-001/telemetry` (un solo nodo). |

El servidor **no** compara el `{node_id}` del topic con `payload.node.id`: la identidad sale solo del payload. Tampoco hay LWT (last will) en el servidor.

Conexión del servidor: TLS con `CERT_REQUIRED`, usuario y contraseña, `keepalive=60`, `connect_async` + `loop_start` (paho reconecta solo y `_on_connect` vuelve a suscribir). Client ID = `MQTT_CLIENT_ID`, o `MQTT_CLIENT_ID-{hostname}` con `MQTT_CLIENT_ID_PER_REPLICA=true` (ADR-002; se recorta con SHA-256 si supera 100 caracteres).

---

## 4. Formato del JSON de los nodos

Orden real que emite el firmware (`json/json_builder.cpp`) y validación del servidor (`models/telemetry.py`, todos los modelos con `extra="allow"`):

```json
{
  "schema_version": "…",
  "message_type": "telemetry",
  "delivery": { "type": "LIVE | BACKLOG" },
  "node": { "id", "alias", "firmware", "boot_counter", "reset_reason" },
  "time": { "ntp_synced", "timestamp_utc", "unix_epoch_s", "last_sync_epoch_s", "clock_drift_ms", "uptime_ms" },
  "sampling": { "sample_sequence", "sample_period_ms", "sample_rate_hz" },
  "adc": { "device", "i2c_address", "i2c_address_note", "resolution_bits",
           "channels": [ { "channel", "channel_name", "sensor_name", "sensor_type", "valid", "gain",
                           "full_scale_range_v", "lsb_v", "conversion_mode", "data_rate_sps", "raw", "voltage_v" } ] },
  "mq": [ { "name", "type", "channel", "rl_ohms", "vout_v", "vref_v", "rs_ohms" } ],
  "environment": {
    "ds18b20": [ { "linked_mq", "valid", "gpio", "rom", "temperature_c" } ],
    "bmp280": { "valid", "temperature_c", "pressure_pa", "raw": {…}, "calibration": { "t1".."t3", "p1".."p9", "h1".."h6" } },
    "bme280": { …igual que bmp280…, "humidity_percent" }
  },
  "device_health": { "heap_bytes", "minimum_heap_bytes", "cpu_frequency_mhz", "sdk_version",
                     "flash_usage_bytes", "wifi_connected", "mqtt_connected" },
  "connectivity": { "wifi": { "ssid", "bssid", "channel", "rssi_dbm", "ip", "mac", "reconnect_counter" },
                    "mqtt": { "last_ack_id", "reconnect_counter" } }
}
```

- Obligatorio: todo, excepto `delivery` (si falta, se trata como `UNSPECIFIED`). Los valores de sensores admiten `null`.
- `time.timestamp_utc` acepta fecha ISO o `""` (BACKLOG sin NTP). `""` se guarda como `device_timestamp = NULL`.
- El servidor envuelve el payload en `TelemetryMessage { payload, topic, received_at, receiver_id }`.
- Consecuencia para la plataforma nueva: el contrato está **atado al hardware E-NOSE** (ADS1115, MQ, BME280…). Un mensaje de otro microcontrolador sería rechazado y descartado.

---

## 5. Lógica de ingesta y deduplicación (`PostgresTelemetryRepository.save`)

Flujo completo por mensaje:

1. **Hilo de paho** (`_on_message`): cuenta el mensaje, `json.loads`, valida con Pydantic, captura `received_at` y agenda `process_telemetry` en el loop de asyncio. Si falla el parseo o la validación, el mensaje se **descarta** (solo log + contador). El PUBACK/ACK al broker no espera a la BD.
2. **Una transacción** en PostgreSQL:
   1. Lee `nodes.last_payload` (estado anterior para eventos de sensor).
   2. Lee el último `NODE_*` en `events` para saber el estado previo del nodo.
   3. Lee `MAX(sample_sequence)` en `measurements` para ese `(node_id, boot_counter)`.
   4. `INSERT INTO measurements … ON CONFLICT (node_id, boot_counter, sample_sequence) DO NOTHING RETURNING id`.
   5. Clasifica:
      - Sin `id` devuelto → **`duplicated`**: busca el `id` canónico y registra `DUPLICATE_MESSAGE`.
      - `seq > previa + 1` → **`sequence_gap`** + evento `SAMPLE_SEQUENCE_GAP {previous_sequence, current_sequence}`.
      - `seq ≤ previa` (identidad nueva) → **`out_of_order`** + `OUT_OF_ORDER_MESSAGE`. En la práctica es un hueco rellenado tarde (BACKLOG).
      - Otro caso (incluido el primer mensaje de un boot) → **`accepted`**.
   6. Si no es `out_of_order` ni duplicado: calcula `node_state` (DISCONNECTED si `wifi_connected` o `mqtt_connected` son falsos, o si todos los sensores están caídos; si no, BACKLOG o LIVE según `delivery`) y emite `NODE_*` solo en transiciones, más `SENSOR_CONNECTED/DISCONNECTED` comparando con el payload anterior (enlazando la desconexión previa).
   7. Inserta la fila en `message_instances` con estado, id canónico y `details` (+ `receiver`).
   8. UPSERT de `nodes`: `last_seen_at` siempre avanza (`GREATEST`); `last_boot_counter`, `last_sample_sequence` y `last_payload` avanzan si es el mismo boot con secuencia ≥, o si es otro boot, la observación es nueva y es LIVE o de boot mayor. Así no asume `boot_counter` monótono.
3. Tras el commit: `broadcast` por WebSocket del mensaje y de los eventos en tiempo real, y envío a Telegram en una tarea aparte.

**Monitor de silencio** (`mark_silent`, cada `min(timeout/3, 5)` s, mínimo 1 s): marca `NODE_DISCONNECTED` (`reason: silence_timeout`) los nodos con `last_seen_at` más viejo que `NODE_SILENCE_TIMEOUT_SECONDS` (15 s) que no estuvieran ya desconectados.

**Puntos ciegos de la detección de huecos:**
- Si se pierden las primeras muestras de un boot, no hay evento (no existe "previa").
- Si se pierden las últimas de un boot (cola en RAM tras corte), tampoco: nadie compara contra el siguiente boot.
- La comparación es contra el **máximo** guardado, no contra los huecos reales, así que un `sequence_gap` no se "cierra" cuando el hueco se rellena después.

**Consultas de lectura:** `history`, `payload_at` y `payload_for_instance` leen de `message_instances` (incluye duplicados) y **excluyen** las filas con `device_timestamp NULL`. `history` limita a 50 por página.

---

## 6. API real

Prefijo `/api` (`api/routes.py`):

| Método y ruta | Qué hace |
|---|---|
| `GET /api/health` | `SELECT 1` en la BD; 503 si falla. Devuelve `mode`, `ingestion` (`disabled/disconnected/stale/receiving`), estado MQTT y del monitor de silencio. |
| `GET /api/nodes` | Último payload de cada nodo (`nodes`). |
| `GET /api/nodes/{node_id}` | Último payload de un nodo. |
| `GET /api/nodes/{node_id}/history?page&page_size≤50&range_window=1d|3d|7d|15d|30d|max&since` | Historial paginado desde `message_instances`. |
| `GET /api/nodes/{node_id}/history/{instance_id}/payload` | Payload de una recepción. |
| `GET /api/nodes/{node_id}/payload-at?timestamp` | Payload más cercano a una hora. |
| `GET /api/events` | Últimos 50 eventos en tiempo real. |
| `GET /api/frontend-config` | Ubicación de los nodos en el mapa. |
| `GET /api/city-weather/{node_id}` | Clima de la ciudad del nodo (servicio externo, caché 10 min). |
| `WS /ws` | Difunde cada mensaje y cada evento en tiempo real. |
| `/` | Frontend estático. |

Sin autenticación en ninguna ruta.

---

## 7. Qué reutilizar y qué rediseñar

| Archivo | Decisión | Motivo |
|---|---|---|
| `config.py` | **Reutilizar y ampliar** | Guardas de producción, carga sin filtrar secretos y `resolve_mqtt_client_id` sirven tal cual. Quitar `frontend_node_locations` y valores E-NOSE; añadir QoS, sesión persistente, auth. |
| `repository/postgres.py` | **Reutilizar la lógica, rediseñar el esquema** | Mantener `ON CONFLICT DO NOTHING`, `message_instances`, UPSERT de `nodes` y migraciones idempotentes. Cambiar: payload crudo (bytes o texto) además del JSONB, no triplicar el payload, añadir `device_id`/tenant y usuarios, `pg_advisory_xact_lock` por nodo, índice por `event_type`, separar los eventos de sensor E-NOSE. Evaluar Alembic. |
| `repository/protocol.py` | **Reutilizar** | La interfaz es genérica; renombrar `TelemetryMessage` al sobre nuevo. |
| `repository/memory.py` | **Reutilizar solo para tests** | Útil como doble de pruebas; prohibido en producción (ya lo está). |
| `hivemq_api/client.py` | **Rediseñar** | Base útil (estado, contadores, reconexión, client ID), pero hay que: suscribir con QoS 1, `clean_session=False` (o MQTT 5 con `session_expiry`), client ID estable, `manual_ack_set(True)` y ACK solo tras el commit, persistir mensajes inválidos en una tabla de rechazados, persistir desconexiones como eventos y quitar el nombre HiveMQ. |
| `models/telemetry.py` | **Rediseñar** | Pasar a un sobre genérico: identidad (`node_id`, `boot_counter`, `sample_sequence`), tiempo (`timestamp_utc` opcional), `delivery` y `data` libre. El modelo E-NOSE puede quedar como un "perfil" opcional. |
| `sensor_events.py` | **Rediseñar** | `node_state` depende de `device_health.wifi/mqtt_connected` y la detección de sensores conoce MQ, DS18B20, BME280, ADS1115. Conservar la idea de "eventos solo en transiciones" y hacerla configurable por tipo de dispositivo. |
| `main.py` | **Reutilizar el patrón** | Orden del lifespan, monitor de silencio con reintento y `broadcast_events` tras commit. Quitar el lanzador zsh (`_run_with_terminal_log`) y la creación de objetos a nivel de módulo (dificulta tests). |
| `api/routes.py` | **Rediseñar** | Añadir login y autorización por usuario/nodo, CRUD de nodos, quitar `city-weather` y `frontend-config` de E-NOSE. Paginación y `range_window` se pueden reutilizar. |
| `api/websocket.py` | **Reutilizar y añadir auth** | Pequeño y correcto; falta autenticar y filtrar por nodo/usuario. |
| `telegram_service.py` | **Reutilizar como notificador opcional** | Ya aislado de la ingesta; generalizarlo a "notificadores". |
| `frontend/*.html`, `colombia.geojson` | **Rediseñar** | Específicos de E-NOSE, sin login. Sirven de referencia visual. |
| `Dockerfile`, `.dockerignore`, `constraints.txt`, `pyproject.toml` | **Reutilizar** | Imagen no-root endurecida, healthcheck, 1 worker; cambiar nombre del paquete. |
| `.env.example` | **Reutilizar como plantilla** | Actualizar variables. |
| `scripts/postgres_backup.py`, `postgres_restore_verify.py`, `postgres_tools.py` | **Reutilizar** | Backups fuera de la app; ajustar a tablas nuevas. |
| `scripts/resilience/*` | **Reutilizar como suite de validación** | Métricas de faltantes por identidad, duplicación y drenaje: sirven para validar QoS 1 + sesión persistente (el caso "backend caído" debería dar 0 pérdidas). |
| `scripts/run_server_logged.sh` | **Dejar atrás** | Ruta fija a la Mac de J y zsh; usar logging estructurado. |
| `tests/test_deployment_hardening.py`, `test_postgres_tools.py`, `test_resilience_analysis.py` | **Reutilizar** | Probar config, Docker y herramientas. |
| `tests/test_api.py`, `test_postgres_integration.py` | **Reutilizar como base, reescribir fixtures** | Atados al payload E-NOSE; `test_health` debe aislar el `.env`. |
| `docs/architecture/decisions/ADR-00*` | **Reutilizar** | ADR-002 (client ID por réplica) aplica directo. |
| `index_temp.js`, `history_temp.js`, `swark-output/`, `.checkpoints/`, `.conda/` | **Dejar atrás** | Temporales o de entorno. |

---

## 8. Acciones urgentes que no dependen de la plataforma nueva

1. **Rotar el token del bot de Telegram** y borrar o sanear los 15 logs `server-*.log` de `E_NOSE_EXPERIMENT_HARNESS/results/` que lo contienen.
2. Hacer un primer commit del servidor E-NOSE (sin `.env`) para tener una línea base versionada antes de copiar código.
