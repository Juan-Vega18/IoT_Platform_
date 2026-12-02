# ADR-003: Contrato del mensaje MQTT (v1)

- **Estado:** propuesta (pendiente de aprobación de J en el PR)
- **Fecha:** 2026-12-02
- **Decide:** J
- **Cierra:** decisiones abiertas 3 (topics) y el §3 "forma del mensaje genérico" de `VISION_Y_REQUISITOS.md`
- **Relacionados:** [ADR-002](ADR-002-broker-hivemq-cloud-y-migracion-a-mosquitto.md), [ADR-004](ADR-004-esquema-postgresql.md)
- **Artefactos normativos:** [`docs/contracts/v1/envelope.schema.json`](../../contracts/v1/envelope.schema.json), [`docs/contracts/v1/device-types/`](../../contracts/v1/device-types/), ejemplos en [`docs/contracts/v1/examples/`](../../contracts/v1/examples/)

## Contexto

El contrato de E-NOSE estaba atado a su hardware (ADS1115, MQ, BME280): todas las secciones eran obligatorias y un mensaje de otro microcontrolador se descartaba (`ANALISIS_CODIGO_E-NOSE.md` §4). Su núcleo científico, en cambio, es genérico y está validado por el paper: identidad `(node_id, boot_counter, sample_sequence)`, tiempo del dispositivo separado del tiempo del servidor, y entrega `LIVE`/`BACKLOG`.

La plataforma nueva es **metrológica**: cada observación debe poder rastrearse hasta el nodo, el arranque y la posición exacta en su secuencia, con su calidad temporal declarada, aunque llegue tarde, repetida o mal formada. Y cualquier MCU que publique JSON por MQTT (ESP32, ESP8266, RP2040, STM32, Raspberry Pi…) debe poder cumplir el contrato con poca memoria.

## Decisión

### 1. Principios

1. **Sobre genérico + datos por tipo de dispositivo.** El sobre (identidad, tiempo, entrega) es común y fijo; `data` lo define el **tipo de dispositivo** con su propio JSON Schema versionado.
2. **La identidad es del dispositivo, el tiempo del servidor es de la plataforma.** El nodo nunca envía `server_received_at`; el servidor nunca corrige el tiempo del dispositivo.
3. **Mínimo obligatorio pequeño.** Un ESP8266 cumple con ~200 bytes de sobre.
4. **Estricto en el sobre, abierto en `data`.** El sobre no admite campos desconocidos (para que un error de escritura no pase como campo extra); `data` sigue lo que diga su esquema.
5. **Nada se descarta.** Lo que no cumpla el contrato se guarda como rechazado con su motivo (ADR-004); el contrato decide si un mensaje es una observación válida, no si se conserva.

### 2. Topics

```text
iot/v1/{tenant_id}/{node_id}/telemetry   nodo → plataforma   observaciones (QoS 1, retain=false)
iot/v1/{tenant_id}/{node_id}/status      nodo → plataforma   estado/LWT (QoS 1, retain=true permitido)
iot/v1/{tenant_id}/{node_id}/ack         plataforma → nodo   reservado: ACK de aplicación (ADR futuro)
iot/v1/{tenant_id}/{node_id}/config      plataforma → nodo   reservado: configuración remota
```

- `v1` es la versión **mayor** del contrato: un cambio incompatible crea `iot/v2/…` y ambas conviven durante la transición.
- `tenant_id` y `node_id`: `^[a-z0-9][a-z0-9-]{2,63}$` (minúsculas, dígitos y guion; sin `+`, `#`, `/` ni espacios). Los **asigna la plataforma** al registrar el nodo; no los inventa el firmware.
- `node_id` es **único en toda la plataforma y nunca se reutiliza**, aunque el nodo se dé de baja. Así la identidad `(node_id, boot_counter, sample_sequence)` es global sin añadir `tenant_id`.
- El worker se suscribe con `$share/ingesta/iot/v1/+/+/telemetry` (y lo mismo para `status`).
- Ningún mensaje de telemetría usa `retain=true`: un mensaje retenido se reentregaría a cada nueva suscripción. Si llega uno retenido, se guarda y se marca (`raw_messages.mqtt_retain`) y se clasifica normalmente; la idempotencia lo convierte en `DUPLICATED`.

**Coherencia obligatoria** (la comprueba el worker; si falla → `REJECTED`, se conserva):

| Debe coincidir | Código de rechazo |
|---|---|
| `{node_id}` del topic = `node.id` del payload | `TOPIC_NODE_MISMATCH` |
| `{tenant_id}` del topic = tenant al que pertenece el nodo registrado | `TOPIC_TENANT_MISMATCH` |
| el nodo existe y está activo | `UNKNOWN_NODE` / `NODE_RETIRED` |
| `device_type` del payload = tipo registrado para el nodo | `DEVICE_TYPE_MISMATCH` |

### 3. Sobre v1

Ejemplo mínimo (lo que un ESP8266 sin RTC debe poder enviar):

```json
{
  "schema_version": "1.0",
  "message_type": "telemetry",
  "device_type": { "id": "generic-env", "version": 1 },
  "node": { "id": "lab-a-node-001", "boot_counter": 12 },
  "sampling": { "sample_sequence": 4812 },
  "time": { "source": "NONE", "uptime_ms": 3600123 },
  "delivery": { "type": "LIVE" },
  "data": { "temperature_c": 21.43 }
}
```

Campos (en negrita, obligatorios):

| Campo | Tipo | Regla |
|---|---|---|
| **`schema_version`** | string | `"1.<minor>"`. El *minor* añade campos opcionales; el servidor acepta cualquier `1.x` y valida con el esquema 1 vigente. |
| **`message_type`** | enum | `telemetry` en el topic `telemetry`; `status` en el topic `status`. |
| **`device_type.id`** | string | Igual patrón que `node_id`. |
| **`device_type.version`** | entero ≥ 1 | Versión del esquema de `data`. Una versión publicada es **inmutable**. |
| **`node.id`** | string | Igual al del topic. |
| **`node.boot_counter`** | entero 0 … 2^53−1 | Contador de arranques **persistido en memoria no volátil** (NVS, EEPROM, flash). Se incrementa **antes** de publicar la primera observación del arranque. No se reinicia nunca (ni al reflashear); si se pierde la NVS, ver §5. |
| `node.firmware` | string ≤ 64 | Versión del firmware. Muy recomendado para trazabilidad. |
| `node.reset_reason` | string ≤ 64 | Motivo del último reinicio, si el MCU lo expone. |
| **`sampling.sample_sequence`** | entero 0 … 2^53−1 | Empieza en **0** en cada arranque y aumenta **exactamente 1** por observación **tomada** (no por mensaje enviado). No se reutiliza dentro del mismo arranque, ni siquiera si la muestra falla: una muestra fallida se envía con `data` que lo indique, no se salta en silencio. |
| `sampling.period_ms` | entero ≥ 0 | Periodo nominal de muestreo. |
| **`time.source`** | enum | De dónde sale `time.device_utc`: `NTP`, `GPS`, `RTC` (reloj con batería no sincronizado en este arranque), `ESTIMATED` (calculado desde la última sincronización + uptime), `NONE`. |
| `time.device_utc` | string o null | RFC 3339 en UTC con `Z` y hasta 6 decimales: `2026-12-02T18:00:00.123Z`. **Obligatorio** salvo con `source = NONE`, en cuyo caso debe omitirse o ser `null`. Es el **instante de la toma**, no del envío. |
| `time.uptime_ms` | entero ≥ 0 | Milisegundos desde el arranque **en el instante de la toma**. Muy recomendado: con `boot_counter` permite reconstruir después el tiempo de un BACKLOG sin reloj (fuera de la ingesta). |
| `time.last_sync_utc` | string o null | Instante de la última sincronización válida. |
| `time.uncertainty_ms` | número ≥ 0 | Incertidumbre estimada del reloj en la toma (deriva acumulada + error de la fuente). Lo declara el nodo; la plataforma no lo inventa. |
| **`delivery.type`** | enum | `LIVE` (enviado al tomarse) o `BACKLOG` (guardado localmente y enviado después). |
| `delivery.attempt` | entero ≥ 1 | Intentos de publicación desde el firmware, si los cuenta. |
| **`data`** | objeto | Validado contra el esquema de `device_type`. |

Limitaciones del sobre (iguales para todos los MCU):

- Codificación **UTF-8**, objeto JSON en la raíz, **sin claves duplicadas** en ningún nivel (un parser típico se queda con la última sin avisar; aquí es `DUPLICATE_KEYS`).
- Tamaño máximo **16 KiB** por mensaje (`PAYLOAD_TOO_LARGE`). Recomendado < 4 KiB para ESP8266.
- Enteros dentro de ±(2^53−1): es el rango exacto de un `double`, así que cualquier parser (incluido JavaScript del panel) los lee sin perder precisión.
- Números no finitos (`NaN`, `Infinity`) no son JSON válido; un sensor sin lectura envía `null` y su esquema lo permite.
- Sin campos desconocidos en el sobre (`additionalProperties: false`). Campos experimentales del fabricante van en `data` o en `ext` (objeto libre, opcional, en la raíz).

### 4. Calidad temporal derivada

El servidor **no corrige** el tiempo. Al guardar, deriva una etiqueta de calidad (ADR-004, `observations.time_quality`) solo a partir de lo declarado:

| `time.source` | `device_utc` | `time_quality` |
|---|---|---|
| `NTP`, `GPS` | presente | `SYNCED` |
| `RTC`, `ESTIMATED` | presente | `UNSYNCED` |
| `NONE` | ausente | `NO_DEVICE_TIME` |
| cualquier otro caso | | rechazo `TIME_INCONSISTENT` |

Además se guarda `device_utc` tal como vino (texto) y parseado (`timestamptz`). La diferencia `server_received_at − device_utc` se calcula en consultas, nunca se escribe sobre el dato.

### 5. Reglas de identidad para el firmware

1. `boot_counter` sube 1 en cada arranque y se guarda en NVS **antes** de la primera publicación.
2. `sample_sequence` sube 1 por observación tomada, empezando en 0.
3. Un reenvío (QoS 1, backlog o reintento manual) publica **los mismos bytes** si es posible y, como mínimo, la **misma observación**: mismo `node`, `sampling`, `time` y `data`. Solo pueden cambiar `delivery` y `ext`.
4. Si la NVS se borra y el contador vuelve a 0, el nodo reutilizaría identidades. Mitigaciones obligatorias: el alta del nodo en la plataforma entrega un `boot_counter` inicial (`> último conocido`) y el firmware lo usa si su NVS está vacía. El servidor detecta y marca la regresión (ADR-004, `BOOT_REGRESSION`).

### 6. Huella de la observación (para distinguir reenvío de conflicto)

Para saber si dos mensajes con la misma identidad son **la misma observación** (reenvío legítimo) o **observaciones distintas** (error grave de firmware o de NVS), el servidor calcula:

```text
observation_sha256 = SHA-256( JCS({ node.id, node.boot_counter, sampling, time, device_type, data }) )
```

donde JCS es la canonicalización JSON de RFC 8785 (orden de claves y formato numérico determinista). Quedan fuera `delivery`, `ext`, `node.firmware`, `node.reset_reason` y `schema_version`, que pueden variar legítimamente entre reenvíos.

- Misma identidad y misma huella → `DUPLICATED`.
- Misma identidad y huella distinta → `IDENTITY_CONFLICT`: se conserva todo, **no** se sobrescribe la observación canónica y se registra un evento de auditoría de severidad alta.

Además se guarda el `SHA-256` de los **bytes crudos** (`payload_sha256`) para la integridad de almacenamiento.

### 7. Esquemas por tipo de dispositivo

- Cada tipo de dispositivo tiene un JSON Schema (draft 2020-12) que valida **solo `data`**.
- Se registran en la plataforma (tabla `device_types`, ADR-004) con su `sha256`; una versión publicada no se edita: se publica la siguiente.
- Un nodo está asociado a un `(device_type.id, version)`; para cambiar de versión se actualiza el registro del nodo, y queda en auditoría.
- Recomendación para esquemas científicos: cada magnitud lleva la unidad en el nombre (`temperature_c`, `pressure_pa`) o un objeto `{ "value", "unit" }` con `unit` de UCUM; nunca una magnitud sin unidad.
- Se incluyen dos tipos de ejemplo en `docs/contracts/v1/device-types/`: `generic-env` (mínimo) y `enose-v2` (perfil del nodo E-NOSE con sus secciones como `data`, para migrar los nodos actuales).

### 8. Mensaje `status`

Mismo sobre, `message_type: "status"`, sin `sampling` ni `time` obligatorios, y `data` libre (por ejemplo `{ "online": false }` como Last Will). Los `status` se guardan en `raw_messages` y auditoría; **no** son observaciones y no consumen `sample_sequence`.

## Consecuencias

- Cualquier MCU con un cliente MQTT, TLS y un `snprintf` cumple el contrato; no hace falta librería JSON completa en el nodo.
- El firmware E-NOSE actual **no** cumple v1 sin cambios (topic, `time.source`, `data`, `node.id` asignado). Hay dos caminos, a decidir en la fase 2: actualizar el firmware, o un **adaptador de ingesta** `enose/+/telemetry → iot/v1/…` que conserve el crudo original y lo marque como adaptado.
- La validación es más estricta que en E-NOSE, pero nada se pierde: los rechazos quedan guardados y se pueden **revalidar** cuando se corrija un esquema.
- La huella JCS exige una implementación de RFC 8785 en el worker (hay librerías en Python; la tarea la verifica con los vectores de prueba del RFC).

## Alternativas descartadas

- **Tiempo del dispositivo como identidad:** no hay reloj fiable sin red (ya descartado en E-NOSE).
- **UUID por mensaje generado en el nodo:** identifica envíos, no observaciones; no permite detectar huecos.
- **`tenant_id` dentro de la identidad:** innecesario si `node_id` es global y no reutilizable; complicaría todas las claves.
- **CBOR/Protobuf:** más compacto, pero rompe "cualquier MCU con JSON" (R1 de la visión). Se puede añadir como `iot/v2` si el tráfico lo exige.
