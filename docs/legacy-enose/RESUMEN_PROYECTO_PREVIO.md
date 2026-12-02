# Resumen del proyecto previo: servidor E-NOSE Fase II

> **Fuentes:** `AGENTS_E-NOSE_original.md` (este mismo directorio, 5 419 líneas, bitácora técnica viva hasta 2026-10-28) y el artículo INFONOR 2026 (`../paper/INFONOR2026_Vega_Contreras_Salas.pdf`).
>
> **Estado del contraste con el código:** verificado el 2026-12-02 contra `/Users/juanvega/Documents/ChatGPT/E_NOSE_SERVER_CODE`. Las correcciones están marcadas **[corregido]** o **[confirmado]**. El detalle (esquema, topics, JSON, ingesta, migraciones y qué reutilizar) está en `ANALISIS_CODIGO_E-NOSE.md`, en este mismo directorio.

---

## 1. Qué era y por qué existía

**E-NOSE Fase II** es un sistema de adquisición metrológica para una campaña longitudinal de unos **2 meses** con sensores de gas MOS de bajo costo (MQ-3, MQ-135, MQ-9) más sensores ambientales (BME280, BMP280, DS18B20) leídos vía ADS1115 por **5 nodos ESP32** a **0,2 Hz** (~1 msg/s agregado, ~4,2 KB/mensaje, ~5,2 M mensajes y ~21 GB de JSON previstos).

**Justificación científica:** la deriva de los sensores MOS solo se puede caracterizar sobre series **continuas, crudas y correctamente fechadas**. Perder una muestra en silencio, reordenarla sin dejar registro o reescribirla introduce sesgos que no se detectan en el análisis. Por eso el problema no era de conectividad sino de **integridad y trazabilidad por observación**.

**Principio rector:** *Preserve first. Process later.* El servidor nunca destruye ni modifica la observación original. Lo inválido o sospechoso se marca y se conserva, no se borra.

**Reparto de responsabilidades:**

| Capa | Hace | No hace |
|---|---|---|
| Firmware ESP32 | Adquirir, preservar lo crudo, documentar contexto, construir JSON, publicar por MQTT, buffer RAM+flash | Filtrar, compensar, estadística, ML, extraer features |
| Broker (HiveMQ Cloud) | Transporte; PUBACK de QoS 1 | No garantiza persistencia en el servidor |
| Backend FastAPI | Validar, deduplicar, clasificar, persistir transaccionalmente, exponer (REST/WS), eventos | Procesamiento científico durante la ingesta |
| Análisis (fase posterior) | Compensación, deriva, ML | — |

---

## 2. Arquitectura

```text
ESP32 ×5 ──MQTT/TLS (QoS 1 al publicar)──► HiveMQ Cloud (serverless gratis)
                                              │  topic enose/{node_id}/telemetry
                                              ▼
                     FastAPI (1 proceso, 1 worker, 1 réplica)
                     ├─ receptor MQTT (paho)  → captura server_received_at
                     ├─ validación Pydantic (TelemetryMessage)
                     ├─ transacción única PostgreSQL por mensaje
                     ├─ eventos (nodo / sensor / ingesta) → WebSocket + Telegram (opcional)
                     ├─ monitor de silencio de nodos
                     └─ REST /api/* + WS /ws + frontend estático
                                              ▼
                     PostgreSQL 17 (Azure Flexible B1MS, 64 GB, TLS verify-full)
```

**Despliegue en producción (desde 2026-10-04):** Azure Container Apps (Consumption, min = max = 1 réplica, 0,25 vCPU / 0,5 GiB), imagen `python:3.14-slim` no-root, secretos como *secretref* de Container Apps, base Azure PostgreSQL. Imagen vigente documentada: `enose-server:1.2.0`.

**Estructura del código** [confirmado; el frontend real es `index.html`, `node-history.html`, `eventos.html` y `colombia.geojson`]:

```text
src/enose_server/
  main.py                  lifespan: abre PG → migra → arranca MQTT; broadcast_events(); run()
  config.py                settings por env; guardas de producción
  models/telemetry.py      contrato Pydantic del payload
  hivemq_api/client.py     cliente paho, diagnóstico, client ID por réplica
  repository/protocol.py   interfaz TelemetryRepository
  repository/postgres.py   asyncpg, esquema, migraciones, save() transaccional
  repository/memory.py     repositorio en memoria (dev/tests)
  sensor_events.py         taxonomía de eventos en tiempo real y transiciones
  telegram_service.py      TelegramNotifier (httpx, aislado de la ingesta)
  api/routes.py            REST
  frontend/                index.html, mapa de Colombia, clima, eventos
scripts/resilience/        herramienta de análisis de pruebas (stdlib + psql)
docs/architecture/decisions/ADR-001, ADR-002
docs/deployment/AZURE.md, DEPLOYMENT_LOG.md
docs/testing/PLAN_PRUEBAS_RESILIENCIA.md, RESULTADOS_PRUEBAS_RESILIENCIA.md
docs/analysis/HANDOFF_FASE_ANALISIS.md
Dockerfile, .dockerignore, constraints.txt, pyproject.toml, .env.example
```

---

## 3. Decisiones técnicas y su porqué

| Decisión | Estado | Por qué | Alternativas descartadas |
|---|---|---|---|
| **FastAPI** | Aceptada | Python, Pydantic encaja con el JSON, WebSocket nativo, docs automáticas, sobra rendimiento para 1 msg/s | Flask |
| **PostgreSQL** | Aceptada | ~5 M filas, consultas temporales, índices, `UNIQUE`, transacciones, JSONB | SQLite (no para producción); CSV/JSONL solo como export |
| **MQTT sobre TLS** | Aceptada | Dispositivos limitados, conectividad intermitente, pub/sub desacopla, PUBACK de QoS 1 permite al nodo avanzar solo con confirmación | HTTP (habría que construir reintento + idempotencia), CoAP (razonable, pero peor para sesiones largas y BACKLOG ordenado), LoRaWAN (hay Wi-Fi; exigía gateways) |
| **HiveMQ Cloud** | **Provisional** | Plan serverless gratis suficiente para la escala experimental | Cambiar solo con comparación documentada (costo, cupo, disponibilidad, latencia, seguridad) |
| **QoS 1 en el nodo** | Aceptada | Mejor duplicado que observación perdida sin rastro | QoS 0 (pérdida silenciosa), QoS 2 (más latencia/tráfico) |
| **Identidad = (node_id, boot_counter, sample_sequence)** | Aceptada | `boot_counter` (NVS) separa reinicios; sin él, un reinicio parecería retroceso de secuencia | Timestamp como clave (no hay NTP sin Wi-Fi) |
| **Payload completo en JSONB + columnas estructuradas** | En uso; decisión formal **abierta** (§15) | Trazabilidad: se puede releer el dato original | Texto crudo exacto, o ambos |
| **`device_timestamp` ≠ `server_received_at`** | Aceptada | Son magnitudes distintas; la diferencia sirve para diagnóstico de latencia | Sustituir uno por otro (prohibido) |
| **`device_timestamp` nullable** | Aceptada (migración 1) | BACKLOG sin NTP llega con `timestamp_utc: ""`; se guarda NULL estructurado y el string vacío intacto en JSONB | Reconstruir el tiempo (prohibido en ingesta) |
| **Transacción única por mensaje; WS/Telegram solo después del commit** | Aceptada | Ningún consumidor ve un dato que aún no existe en la base | — |
| **Arranque: PG listo antes que MQTT** | Aceptada | "Prefiero no recibir a recibir sin poder guardar" | — |
| **Producción prohíbe el repositorio en memoria** | Aceptada (§51) | Evitar desplegar sin persistencia por accidente | — |
| **Sin infraestructura extra** (Redis, Kafka, Celery, K8s, Timescale…) | Aceptada | El reto es integridad, no throughput | — |
| **1 proceso / 1 worker / 1 réplica** | Aceptada | Suscriptor MQTT, monitor de silencio y manager WS viven en memoria | Escalar horizontalmente |
| **Client ID MQTT por réplica** (ADR-002) | Aceptada (1.2.0) | Azure solapa réplicas; con ID fijo se expulsaban (77 takeovers en ~100 s el 2026-10-05) | ID fijo (válido solo en hosts stop-before-start) |
| **Backups fuera de FastAPI** (pg_dump custom, restore en BD temporal aislada) | Aceptada (§51.6) | Separar operación de la app; no exponer contraseña en argumentos | — |
| **Telegram opcional, aislado** | Implementado | Notificar sin bloquear ingesta | — |
| **Docs como ADR** | Norma | Documentar razón técnica + razón metrológica | — |

---

## 4. Modelo de datos

| Tabla | Rol |
|---|---|
| `measurements` | Fuente de verdad. Una fila canónica por identidad (`UNIQUE (node_id, boot_counter, sample_sequence)`), `device_timestamp` (nullable), `server_received_at`, `topic`, `payload` JSONB, `persisted_at` (migración 2, `clock_timestamp()`). [corregido] El JSONB es el payload **re-serializado por Pydantic** (`model_dump`), no los bytes originales; y el payload se guarda tres veces (`measurements`, `message_instances`, `nodes.last_payload`). |
| `message_instances` | Auditoría: **cada** recepción, incluidos duplicados. `ingestion_status ∈ {accepted, duplicated, sequence_gap, out_of_order}`, `canonical_measurement_id`, `details` JSONB (incluye `receiver`). |
| `nodes` | Proyección del estado actual por nodo (último payload, boot, secuencia, `last_seen_at`). Evita escanear millones de filas. |
| `events` | Diagnóstico operativo e ingesta, separado de la medición. |
| `schema_migrations` | Migraciones versionadas idempotentes al arrancar. |

**Clasificación de ingesta** (por `(node_id, boot_counter)`):

| Estado | Condición | Efecto |
|---|---|---|
| NEW / accepted | Identidad nueva, secuencia = última + 1 | Inserta; actualiza proyección |
| DUPLICATED | Identidad ya existe | No inserta medición; sí registra instancia y evento `DUPLICATE_MESSAGE` |
| SEQUENCE_GAP | Secuencia mayor con huecos | Inserta; evento `SAMPLE_SEQUENCE_GAP` con el rango exacto |
| OUT_OF_ORDER | Secuencia ≤ última persistida | Inserta; evento `OUT_OF_ORDER_MESSAGE`; no retrocede la proyección |

Ninguna clasificación descarta datos.

**Eventos en tiempo real:** `NODE_LIVE`, `NODE_BACKLOG`, `NODE_DISCONNECTED`, `SENSOR_CONNECTED`, `SENSOR_DISCONNECTED` (solo en transiciones, no repetidos).

**Contrato JSON (secciones):** `schema_version`, `message_type`, `node` (id, alias, firmware, boot_counter, reset_reason), `time` (timestamp_utc, unix_epoch_s, ntp_synced, last_sync_epoch_s), `sampling` (sample_sequence, período), `adc`, `mq`, `environment`, `device_health`, `connectivity`, `delivery.type ∈ {LIVE, BACKLOG}` (opcional → `UNSPECIFIED`). Pydantic admite campos extra para extensiones compatibles. [corregido] Todas las secciones son obligatorias salvo `delivery`; un JSON que no valida se **descarta** (solo log y contador), no se conserva.

**API real** [corregido]: `GET /api/health`, `/api/nodes`, `/api/nodes/{id}`, `/api/nodes/{id}/history?page&page_size≤50&range_window`, `/history/{instance_id}/payload`, `/payload-at?timestamp`, `/api/events`, `/api/frontend-config`, `/api/city-weather/{id}`, `WS /ws`. **No existe** `/api/nodes/{id}/events`. El contrato formal de API y de WS seguía **abierto**.

---

## 5. Firmware y resiliencia (lado nodo, según el paper)

- **StorageManager:** LIVE si hay MQTT y no hay backlog; si no, batch RAM de **16** muestras → archivo FIFO en **LittleFS** con longitud + JSON + **CRC32** y estructuras de control.
- **Conservar hasta confirmar:** el registro se libera solo tras su PUBACK; **un mensaje en vuelo**; intervalo de drenaje 250 ms (4 Hz teórico) pero la tasa real la fija la latencia del PUBACK (~0,5–0,7 Hz).
- **Admisión preventiva:** reserva un batch de margen; al llenarse declara `STORAGE_FULL` en vez de sobrescribir.
- **BootManager:** `boot_counter` en NVS, `sample_sequence` reinicia en 0 en cada arranque.
- **Condición de estabilidad:** solo converge si la frecuencia de drenaje supera la de adquisición.

---

## 6. Resultados del paper (INFONOR 2026, aceptado; versión final 2026-10-19)

*Arquitectura IoT de bajo costo con integridad y trazabilidad de datos para campañas científicas longitudinales* — J. D. Vega Jurado, A. L. Contreras, C. A. Salas (UNAB).

**Un nodo, backend local (Tabla 4):**

| Métrica | 5 min (n=3) | 20 min (n=2) | 30 min (n=1) |
|---|---|---|---|
| Latencia PUBACK media | 0,848 s | 0,927 s | 0,968 s |
| Frecuencia efectiva BACKLOG | 0,575 Hz | 0,514 Hz | 0,491 Hz |
| Frecuencia neta de recuperación | 0,375 Hz | 0,314 Hz | 0,291 Hz |
| Duplicación | 10,6 % | 27,0 % | 33,3 % |
| Tiempo de drenaje | 179 s | 794 s | 1 263 s |

El modelo de drenaje predice los tiempos con error de 12 %, 3,8 % y 2,2 %. Persistidas + duplicadas = transmitidas: **cero pérdidas** en BACKLOG.

**Agotamiento de flash:** `STORAGE_FULL` controlado a 24 batches = 384 muestras ≈ **32 min** de autonomía a 0,2 Hz; drenaje 1 339 s vs 1 318 s predichos (1,6 %).

**Cinco nodos, backend en Azure (Tabla 5):**

| Prueba | Resultado |
|---|---|
| Línea base 60 min | 0 faltantes de 3 599 (sesión completa 12 125/12 125); duplicación 5,5 %, casi toda en LIVE |
| Wi-Fi caído 5 min, 5 nodos (n=3) | 0 faltantes de 1 967; 0 gaps/out-of-order; drenaje 0,688 Hz; duplicación 15,3 ± 12,6 %; r(dup, recuperación) = −0,988 |
| Corte de energía (1 nodo) | 48/48 registros de flash recuperados con su boot original; **10 muestras en RAM perdidas** (sin evento de gap, pérdida de cola invisible) |
| Backend detenido 5 min | **339 observaciones perdidas** (67–68 por nodo); los nodos recibieron PUBACK y liberaron; un `SAMPLE_SEQUENCE_GAP` por nodo con rango exacto; ningún evento de disponibilidad |

Latencias: nodo→servidor (LIVE) ≈ 1,7 s; servidor→PostgreSQL ≈ 10 ms.

**Conclusión del paper:** la identidad por observación funciona; las dos pérdidas medidas (cola RAM y backend caído) son límites declarados. Extensión de mayor prioridad: **cerrar la brecha entre PUBACK del broker y persistencia en BD** con suscripción QoS 1 + sesión persistente + client ID estable.

---

## 7. Deudas técnicas y problemas abiertos

### Críticas (afectan integridad)
1. **El backend se suscribe con QoS 0 y clean session** (AGENTS §54.3–54.4: "SUBACK QoS 0"). Aunque el nodo publica con QoS 1, el broker entrega al servidor con QoS 0 y no guarda nada mientras el servidor está caído. Esto explica las 339 pérdidas de T5 y las del solape de réplicas. **Es la razón principal de la plataforma nueva.** [confirmado: `client.subscribe(topic)` sin `qos` y `mqtt.Client` con `clean_session` por defecto] Además, `_on_message` retorna antes de persistir, así que con QoS 1 también hace falta ACK manual tras el commit.
2. **Sin ACK de aplicación:** el nodo libera al recibir el PUBACK del broker, no la confirmación de persistencia (§48).
3. **Pérdida de cola RAM** tras corte de energía (hasta 15 muestras) sin evento de gap.
4. **Concurrencia por nodo** sin `pg_advisory_xact_lock` (riesgo aceptado; es el arreglo documentado si aparece). [confirmado] Los mensajes se procesan como corrutinas concurrentes con un pool de 5 conexiones.

### Operativas
5. Autenticación del frontend **abierta** (§30.19); el allow-list de IP se quitó temporalmente el 2026-10-15 y la web quedó pública sin login.
6. **Token de Telegram en logs** (httpx imprime la URL); hay que rotarlo (§53.5). [confirmado] El código ya silencia httpx, pero 15 logs en `E_NOSE_EXPERIMENT_HARNESS/results/` contienen el token.
7. Monitor externo de `/api/health` con alerta, simulacro de restore, alerta de presupuesto: pendientes.
8. **Cupo de HiveMQ:** plan gratis 10 GB/mes frente a ~11 GB/mes estimados.
9. **Almacenamiento:** ~3 KB/fila en `measurements` y otro tanto en `message_instances` (payload duplicado); ~35–38 GB en 61 días.
10. Desconexiones MQTT del servidor se loguean pero no se persisten como eventos. [confirmado]
11. Contratos de API, WebSocket, máquina de estados del nodo y taxonomía de eventos nunca se formalizaron.
12. Tests de `test_health` usan el `.env` local real; aislar configuración de tests. [confirmado]
19. El repositorio git del servidor no tiene ningún commit. [nuevo]
20. La detección de huecos no ve pérdidas al inicio ni al final de un boot. [nuevo]

### Heurística de eventos
13. BACKLOG sin MQTT se clasifica como `DISCONNECTED` y suprime eventos de sensor (§56.3); `NODE_BACKLOG` llega ~2 min tarde (§50).
14. Proyección `nodes` asumía `boot_counter` monótono: corregido en 1.1.0/1.2.0 (§54.11), con un caso residual aceptado.

### Firmware / hardware (fuera del servidor)
15. Bloqueo I2C del ADS1115 tras falla de 3,3 V; flapping de BME280/BMP280/DS18B20; brown-out en node-001; canales MQ sospechosos (§55–56).
16. Nodos 2–5 sin LittleFS utilizable hasta el 2026-10-16; `storage_state` no confiable.
17. Tras varios cortes sin reinicio, un nodo puede no reconectar solo.
18. `device_health.mqtt_connected` sin semántica final.

---

## 8. Qué se reutiliza en la plataforma nueva

| Reutilizar tal cual (concepto y probablemente código) | Adaptar | Dejar atrás |
|---|---|---|
| Identidad `(node_id, boot_counter, sample_sequence)` y `UNIQUE` | Contrato Pydantic: pasar de esquema E-NOSE fijo a **sobre genérico** (identidad + tiempo + `data` libre) | Esquema de sensores MQ/ADS1115 en el modelo |
| Separación `measurements` / `message_instances` / `nodes` / `events` | Suscripción: **QoS 1 + sesión persistente + client ID estable** | QoS 0 + clean session |
| Transacción única por mensaje; WS solo tras commit | Proyección `nodes` con liveness separada de ordenamiento (lógica de 1.2.0) | Repositorio en memoria en producción |
| `device_timestamp` nullable vs `server_received_at`; payload en JSONB | Topic `enose/{id}/telemetry` → convención genérica por tenant/dispositivo | Topics atados al proyecto |
| Arranque PG antes que MQTT; guardas de producción en `config.py` | Taxonomía de eventos, formalizada y genérica | Heurísticas de eventos de sensores específicos |
| Migraciones versionadas idempotentes; `persisted_at` en dos pasos | Frontend: añadir **login** y multiusuario | Acceso sin autenticación / allow-list como sustituto |
| Client ID por réplica (ADR-002); 1 réplica | Telegram como notificador genérico opcional | — |
| Dockerfile no-root, `constraints.txt`, backups fuera de la app | Herramienta `scripts/resilience` como suite de validación de la plataforma | — |
| Método de validación del paper (faltantes por identidad, tasas de drenaje, duplicación) | — | — |
| Firmware: StorageManager, BootManager, conservar hasta PUBACK | Firmware de referencia para "cualquier microcontrolador" | — |

---

## 9. Contraste con el código real

Hecho el 2026-12-02. Resultado punto por punto, esquema real, topics, JSON, ingesta, migraciones y clasificación de archivos en `ANALISIS_CODIGO_E-NOSE.md`. Los tests no se ejecutaron (hay 68 funciones `test_`).
