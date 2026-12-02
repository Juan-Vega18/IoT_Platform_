# ADR-004: Esquema de PostgreSQL y transacción de ingesta

- **Estado:** propuesta (pendiente de aprobación de J en el PR)
- **Fecha:** 2026-12-02
- **Decide:** J
- **Relacionados:** [ADR-001](ADR-001-arquitectura-de-ingesta.md) (ACK tras `COMMIT`), [ADR-002](ADR-002-broker-hivemq-cloud-y-migracion-a-mosquitto.md), [ADR-003](ADR-003-contrato-del-mensaje.md)
- **Cierra:** decisiones abiertas 4 (modelo de usuarios, parcial) y 5 (payload guardado una sola vez) de `VISION_Y_REQUISITOS.md`

## Contexto

El esquema de E-NOSE (`ANALISIS_CODIGO_E-NOSE.md` §2 y §5) acertó en lo esencial: `UNIQUE (node_id, boot_counter, sample_sequence)`, una fila de auditoría por recepción y clasificación de cada llegada. Pero tenía fallos que en una plataforma metrológica no son aceptables:

| # | Fallo documentado en E-NOSE | Corrección en este ADR |
|---|---|---|
| F1 | Suscripción QoS 0 + clean session; ACK antes de persistir | ACK manual **después del `COMMIT`** (§5) |
| F2 | El JSONB era el payload **re-serializado** por Pydantic, no lo recibido | `raw_messages.payload` guarda los **bytes exactos** + SHA-256 (§2) |
| F3 | JSON inválido o fuera de modelo se **descartaba** (solo log) | Todo mensaje entregado por el broker se guarda; los inválidos como `REJECTED` con código (§2) |
| F4 | Payload guardado tres veces (`measurements`, `message_instances`, `nodes.last_payload`) | Bytes una vez en `raw_messages`; `observations.data` es la única copia de consulta; `node_state` guarda un puntero (§2) |
| F5 | Sin bloqueo por nodo: dos mensajes del mismo nodo podían clasificarse en paralelo con la misma "última secuencia" | `pg_advisory_xact_lock` por nodo dentro de la transacción (§4) |
| F6 | Huecos invisibles al inicio de un arranque y "gap" que no se cierra al rellenarse | Inicio de arranque con secuencia > 0 cuenta como `GAP`; los huecos **actuales** salen de una vista derivada (§3) |
| F7 | Un reenvío con contenido distinto se trataba como duplicado normal | `IDENTITY_CONFLICT` por huella de observación (ADR-003 §6) |
| F8 | Desconexiones del servidor solo en memoria | Eventos `WORKER_CONNECTED/DISCONNECTED` en `audit_events` (§3) |
| F9 | Filas editables; sin registro de quién cambió qué | Tablas de evidencia **solo de inserción** (triggers) y auditoría de cambios administrativos (§2, §6) |

## Decisión

### 1. Principios

1. **La evidencia es inmutable.** `raw_messages`, `observations`, `audit_events` y `device_types` no admiten `UPDATE` ni `DELETE` (única excepción: fijar `raw_messages.observation_id` una vez, ver DDL).
2. **Una verdad, el resto derivado.** La verdad son los bytes de `raw_messages`. `observations` es su interpretación validada; `node_state` y `missing_sequences` se pueden reconstruir desde ellas.
3. **Tiempos separados y nombrados.** `device_utc` (lo que dice el nodo), `server_received_at` (callback MQTT del worker), `persisted_at` (`clock_timestamp()` del INSERT). Nunca se sobrescribe uno con otro.
4. **El ACK al broker es la última operación**, siempre después del `COMMIT`.
5. **PostgreSQL 16** como base; **TimescaleDB opcional** y sin romper la unicidad de identidad (§7).
6. **Migraciones con Alembic**, versionadas en el repo; sin `CREATE TABLE IF NOT EXISTS` al arrancar (E-NOSE lo hacía).

### 2. Tablas

| Tabla | Rol | Mutabilidad |
|---|---|---|
| `tenants`, `users`, `tenant_members` | Multiusuario: un usuario pertenece a uno o varios tenants con rol `owner`/`operator`/`viewer` | Editable, con auditoría |
| `device_types` | Esquemas de `data` por `(id, version)` con su SHA-256 | **Inmutable** |
| `nodes` | Registro de nodos; `node_id` global, nunca se borra ni se reutiliza (baja = `retired`) | Editable, con auditoría |
| `raw_messages` | **Cada** mensaje entregado por el broker: bytes, hash, metadatos MQTT, broker, réplica, resultado de validación y clasificación | **Inmutable** |
| `observations` | **Una fila por identidad** `(node_id, boot_counter, sample_sequence)`: la observación canónica (primera recepción válida) | **Inmutable** |
| `node_state` | Último estado conocido por nodo (puntero a la observación) | Proyección |
| `audit_events` | Eventos de ingesta y de administración | **Inmutable** |
| `missing_sequences` (vista) | Huecos actuales por `(node_id, boot_counter)` | Derivada |

Las credenciales MQTT por nodo y las sesiones de login se definirán en el ADR de autenticación (fase 2).

### 3. Clasificación de cada recepción aceptada

Se calcula **dentro de la transacción, con el lock del nodo**, comparando con lo ya guardado para `(node_id, boot_counter)`:

| Clasificación | Condición | ¿Crea observación? | Evento de auditoría |
|---|---|---|---|
| `NEW` | Identidad nueva y `seq = máx + 1` (o `seq = 0` como primera del arranque) | Sí | — |
| `GAP` | Identidad nueva y `seq > máx + 1`, **o primera del arranque con `seq > 0`** | Sí | `SEQUENCE_GAP_DETECTED {from, to}` (WARNING) |
| `OUT_OF_ORDER` | Identidad nueva y `seq < máx` (rellena un hueco, típico de BACKLOG) | Sí | `OUT_OF_ORDER_RECEIVED` (INFO) |
| `DUPLICATED` | Identidad existente y misma `observation_sha256` | No (enlaza a la canónica) | `DUPLICATE_RECEIVED` (INFO) |
| `IDENTITY_CONFLICT` | Identidad existente y **distinta** `observation_sha256` | No; la canónica no se toca | `IDENTITY_CONFLICT` (CRITICAL) |

Eventos adicionales:

- `BOOT_REGRESSION` (CRITICAL): llega un `boot_counter` menor que el máximo conocido del nodo como `LIVE`. Indica NVS borrada (ADR-003 §5.4). La observación se guarda igual si su identidad es nueva.
- `MESSAGE_REJECTED` (WARNING): con `rejection_code` y el `node_id` del topic si se pudo leer.
- `WORKER_CONNECTED` / `WORKER_DISCONNECTED` (INFO/WARNING): con `receiver_id`, `broker_id` y código de motivo MQTT. Permiten cruzar una ventana de caída con los huecos.

Un `GAP` registra **cuándo se detectó** un hueco; `missing_sequences` dice **qué falta hoy**. Si el hueco se rellena con un `OUT_OF_ORDER`, desaparece de la vista y el evento histórico queda.

Punto ciego que sigue abierto: las últimas muestras de un arranque que nunca llegan (corte con backlog en RAM) no se pueden detectar sin que el nodo informe dónde terminó. Ver "Pendiente".

### 4. Transacción de ingesta (por mensaje)

```text
callback MQTT (hilo del cliente):
  server_received_at = now(UTC); encolar (bytes, topic, qos, retain, dup, mid) en orden de llegada

worker (por mensaje, en orden de llegada por conexión):
  1. Pre-validar fuera de la BD: tamaño, UTF-8, JSON, claves duplicadas, sobre (ADR-003),
     coherencia topic/registro, esquema de data, huella JCS.
  BEGIN
  2. SELECT pg_advisory_xact_lock(hashtextextended(node_id, 0))   -- si hay node_id
  3. Si ACCEPTED: SELECT observation_id, observation_sha256 FROM observations WHERE identidad
     → si existe: DUPLICATED (misma huella) o IDENTITY_CONFLICT (huella distinta)
     → si no:     NEW / GAP / OUT_OF_ORDER según el máximo del (node_id, boot_counter)
  4. INSERT raw_messages (validation_status, rejection_code | identidad, classification,
                          observation_id de la canónica si ya existía) RETURNING id
  5. Si la identidad es nueva: INSERT observations (first_raw_message_id = id)
                               UPDATE raw_messages SET observation_id (única vez permitida)
     UPSERT node_state (solo avanza con la regla de E-NOSE 1.2.0: mismo boot con seq mayor,
     o boot distinto con LIVE o boot mayor)
  6. INSERT audit_events que correspondan
  COMMIT
  7. client.ack(mid)            -- solo si el COMMIT tuvo éxito
  8. Difusión en tiempo real (WebSocket), siempre después del COMMIT
```

Reglas de la transacción:

- **Fallo antes del `COMMIT`** (BD caída, error inesperado): `ROLLBACK`, **no** se envía ACK y el worker **cierra la conexión MQTT** y se reconecta con la misma sesión. MQTT solo reentrega los mensajes sin ACK al reconectar; sin desconexión, el mensaje quedaría colgado. El ACK de los mensajes posteriores no puede adelantarse al del fallido (ver la regla siguiente).
- **Orden de los ACK**: MQTT exige enviar los PUBACK en el orden en que se recibieron los PUBLISH (MQTT 3.1.1 §4.6; MQTT 5 §4.6). El worker procesa en orden por conexión (o en paralelo por nodo pero confirma en orden de llegada). Escalar = más réplicas con suscripción compartida, no más paralelismo dentro de una conexión.
- **Rechazo no es error**: un mensaje inválido se guarda (`REJECTED`), se hace `COMMIT` y se envía ACK. Lo que nunca se confirma es un mensaje no guardado.
- Un mensaje rechazado no reserva identidad: si luego se corrige su esquema, se **revalida** desde `raw_messages` y crea la observación con `first_raw_message_id` apuntando a esa fila cruda (procedimiento con evento `REVALIDATED`).

### 5. Códigos de rechazo (`raw_messages.rejection_code`)

`PAYLOAD_TOO_LARGE`, `INVALID_UTF8`, `INVALID_JSON`, `DUPLICATE_KEYS`, `ENVELOPE_INVALID`, `UNSUPPORTED_SCHEMA_VERSION`, `TOPIC_INVALID`, `TOPIC_NODE_MISMATCH`, `TOPIC_TENANT_MISMATCH`, `UNKNOWN_NODE`, `NODE_RETIRED`, `DEVICE_TYPE_MISMATCH`, `DATA_SCHEMA_INVALID`, `TIME_INCONSISTENT`. El detalle (ruta JSON del error, mensaje del validador) va en `rejection_detail`.

### 6. Roles de base de datos

| Rol | Permisos |
|---|---|
| `iot_migrator` | DDL (Alembic). Único que puede desactivar triggers, y solo dentro de una migración registrada. |
| `iot_worker` | `INSERT` en `raw_messages`, `observations`, `audit_events`; `UPDATE` en `node_state` y `raw_messages(observation_id)`; `SELECT` de catálogo. |
| `iot_api` | `SELECT` de todo; `INSERT/UPDATE` en catálogo (`tenants`, `users`, `nodes`, `device_types`), siempre con su `audit_events`. |

### 7. TimescaleDB (opcional)

Una hypertable exige que **toda restricción única incluya la columna de partición** (tiempo). `UNIQUE (node_id, boot_counter, sample_sequence)` no la incluye, así que convertir `observations` en hypertable **rompería la garantía de identidad**. Decisión:

- Fase 2: `observations` es una tabla normal de PostgreSQL. A las tasas previstas (decenas de nodos, ~1 Hz) PostgreSQL con los índices de abajo es suficiente.
- Si más adelante se adopta TimescaleDB: la identidad se mueve a una tabla `observation_identities (node_id, boot_counter, sample_sequence) PRIMARY KEY → observation_id` (normal, pequeña) y `observations` pasa a hypertable por `server_received_at`. Se hace con un ADR propio y una migración probada con el banco de resiliencia.
- `raw_messages` puede comprimirse por antigüedad, pero nunca borrarse desde la aplicación.

### 8. DDL de referencia

Probado en PostgreSQL 16 el 2026-12-02 (creación, triggers de inmutabilidad, vista de huecos con secuencia `0, 1, 4, 2` → falta `3`, y rechazo `INVALID_UTF8` guardado). La implementación (fase 2, tarea T2.4) lo traduce a una migración de Alembic; este bloque es normativo en estructura y restricciones, no en estilo.

```sql
-- ========== Catálogo ==========
CREATE TABLE tenants (
    tenant_id     TEXT PRIMARY KEY CHECK (tenant_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
    name          TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE users (
    user_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,              -- argon2id; nunca la contraseña
    is_active     BOOLEAN NOT NULL DEFAULT true,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE tenant_members (
    tenant_id     TEXT   NOT NULL REFERENCES tenants,
    user_id       BIGINT NOT NULL REFERENCES users,
    role          TEXT   NOT NULL CHECK (role IN ('owner','operator','viewer')),
    PRIMARY KEY (tenant_id, user_id)
);

CREATE TABLE device_types (
    device_type_id TEXT    NOT NULL CHECK (device_type_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
    version        INTEGER NOT NULL CHECK (version >= 1),
    data_schema    JSONB   NOT NULL,          -- JSON Schema de 'data' (ADR-003 §7)
    schema_sha256  BYTEA   NOT NULL CHECK (octet_length(schema_sha256) = 32),
    description    TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (device_type_id, version)
);

CREATE TABLE nodes (
    node_id             TEXT PRIMARY KEY CHECK (node_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
    tenant_id           TEXT    NOT NULL REFERENCES tenants,
    device_type_id      TEXT    NOT NULL,
    device_type_version INTEGER NOT NULL,
    alias               TEXT,
    initial_boot_counter BIGINT NOT NULL DEFAULT 0,  -- ADR-003 §5.4
    status              TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    retired_at          TIMESTAMPTZ,
    FOREIGN KEY (device_type_id, device_type_version) REFERENCES device_types
);
-- node_id nunca se borra ni se reutiliza: baja = status 'retired'.

-- ========== Recepción cruda: cada mensaje que entrega el broker ==========
CREATE TABLE raw_messages (
    raw_message_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    server_received_at TIMESTAMPTZ NOT NULL,          -- capturado en el callback MQTT
    persisted_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    receiver_id        TEXT NOT NULL,                 -- client ID de la réplica del worker
    broker_id          TEXT NOT NULL,                 -- p. ej. 'hivemq-cloud', 'mosquitto-prod'
    topic              TEXT NOT NULL,
    mqtt_qos           SMALLINT NOT NULL CHECK (mqtt_qos IN (0,1,2)),
    mqtt_retain        BOOLEAN  NOT NULL,
    mqtt_dup           BOOLEAN  NOT NULL,
    payload            BYTEA    NOT NULL,             -- bytes exactos recibidos
    payload_sha256     BYTEA    NOT NULL CHECK (octet_length(payload_sha256) = 32),
    payload_size       INTEGER  NOT NULL CHECK (payload_size = octet_length(payload)),
    validation_status  TEXT NOT NULL CHECK (validation_status IN ('ACCEPTED','REJECTED')),
    rejection_code     TEXT,
    rejection_detail   JSONB,
    -- identidad extraída si se pudo leer (también en rechazados, para auditoría)
    node_id            TEXT,
    boot_counter       BIGINT,
    sample_sequence    BIGINT,
    classification     TEXT CHECK (classification IN
                         ('NEW','GAP','OUT_OF_ORDER','DUPLICATED','IDENTITY_CONFLICT')),
    observation_id     BIGINT,                        -- FK abajo
    CHECK ((validation_status = 'REJECTED') = (rejection_code IS NOT NULL)),
    CHECK ((validation_status = 'ACCEPTED') = (classification IS NOT NULL))
);
CREATE INDEX raw_messages_node_received_idx ON raw_messages (node_id, server_received_at DESC);
CREATE INDEX raw_messages_rejected_idx ON raw_messages (rejection_code, server_received_at DESC)
    WHERE validation_status = 'REJECTED';
CREATE INDEX raw_messages_sha_idx ON raw_messages (payload_sha256);

-- ========== Observaciones canónicas: una fila por identidad ==========
CREATE TABLE observations (
    observation_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    node_id              TEXT   NOT NULL REFERENCES nodes,
    boot_counter         BIGINT NOT NULL CHECK (boot_counter BETWEEN 0 AND 9007199254740991),
    sample_sequence      BIGINT NOT NULL CHECK (sample_sequence BETWEEN 0 AND 9007199254740991),
    first_raw_message_id BIGINT NOT NULL UNIQUE REFERENCES raw_messages,
    device_type_id       TEXT    NOT NULL,
    device_type_version  INTEGER NOT NULL,
    schema_version       TEXT    NOT NULL,
    delivery_type        TEXT    NOT NULL CHECK (delivery_type IN ('LIVE','BACKLOG')),
    time_source          TEXT    NOT NULL CHECK (time_source IN ('NTP','GPS','RTC','ESTIMATED','NONE')),
    time_quality         TEXT    NOT NULL CHECK (time_quality IN ('SYNCED','UNSYNCED','NO_DEVICE_TIME')),
    device_utc_raw       TEXT,                        -- texto tal como vino
    device_utc           TIMESTAMPTZ,                 -- parseado, NULL si NO_DEVICE_TIME
    device_uptime_ms     BIGINT,
    time_uncertainty_ms  DOUBLE PRECISION,
    server_received_at   TIMESTAMPTZ NOT NULL,        -- de la primera recepción
    persisted_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    observation_sha256   BYTEA NOT NULL CHECK (octet_length(observation_sha256) = 32),
    data                 JSONB NOT NULL,              -- copia de consulta; la verdad es raw_messages.payload
    UNIQUE (node_id, boot_counter, sample_sequence),
    FOREIGN KEY (device_type_id, device_type_version) REFERENCES device_types,
    CHECK ((time_quality = 'NO_DEVICE_TIME') = (device_utc IS NULL))
);
CREATE INDEX observations_node_device_time_idx ON observations (node_id, device_utc DESC);
CREATE INDEX observations_node_received_idx    ON observations (node_id, server_received_at DESC);

ALTER TABLE raw_messages ADD CONSTRAINT raw_messages_observation_fk
    FOREIGN KEY (observation_id) REFERENCES observations;

-- ========== Proyección de estado (derivable; se puede reconstruir) ==========
CREATE TABLE node_state (
    node_id              TEXT PRIMARY KEY REFERENCES nodes,
    last_seen_at         TIMESTAMPTZ NOT NULL,
    last_boot_counter    BIGINT NOT NULL,
    last_sample_sequence BIGINT NOT NULL,
    last_observation_id  BIGINT NOT NULL REFERENCES observations
);

-- ========== Auditoría (solo inserción) ==========
CREATE TABLE audit_events (
    audit_event_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    actor_type      TEXT NOT NULL CHECK (actor_type IN ('worker','user','system','migration')),
    actor_id        TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    severity        TEXT NOT NULL CHECK (severity IN ('INFO','WARNING','CRITICAL')),
    tenant_id       TEXT REFERENCES tenants,
    node_id         TEXT,
    raw_message_id  BIGINT REFERENCES raw_messages,
    observation_id  BIGINT REFERENCES observations,
    details         JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_events_node_idx ON audit_events (node_id, occurred_at DESC);
CREATE INDEX audit_events_type_idx ON audit_events (event_type, occurred_at DESC);

-- ========== Inmutabilidad ==========
CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% es solo de inserción (ADR-004)', TG_TABLE_NAME;
END $$;

CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER observations_immutable BEFORE UPDATE OR DELETE ON observations
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER device_types_immutable BEFORE UPDATE OR DELETE ON device_types
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- raw_messages: los bytes y la recepción no cambian nunca; solo se permite
-- completar observation_id una vez (la fila cruda se inserta antes que la observación).
CREATE FUNCTION raw_messages_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'raw_messages es solo de inserción (ADR-004)';
    END IF;
    IF OLD.observation_id IS NOT NULL
       OR (to_jsonb(NEW) - 'observation_id') IS DISTINCT FROM (to_jsonb(OLD) - 'observation_id') THEN
        RAISE EXCEPTION 'raw_messages: solo se puede fijar observation_id una vez (ADR-004)';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER raw_messages_immutable BEFORE UPDATE OR DELETE ON raw_messages
    FOR EACH ROW EXECUTE FUNCTION raw_messages_guard();

-- ========== Huecos actuales (derivados, nunca almacenados como verdad) ==========
CREATE VIEW missing_sequences AS
SELECT node_id, boot_counter,
       prev_seq + 1 AS first_missing,
       sample_sequence - 1 AS last_missing,
       sample_sequence - prev_seq - 1 AS missing_count
FROM (
    SELECT node_id, boot_counter, sample_sequence,
           COALESCE(lag(sample_sequence) OVER w, -1) AS prev_seq
    FROM observations
    WINDOW w AS (PARTITION BY node_id, boot_counter ORDER BY sample_sequence)
) s
WHERE sample_sequence - prev_seq > 1;
```

## Consecuencias

- Ningún mensaje que el broker entregue desaparece sin rastro: o es una observación, o es un duplicado/conflicto enlazado, o es un rechazo con motivo.
- El almacenamiento crece por recepción (bytes crudos) y no por triplicado: es más barato que E-NOSE pese a guardar más evidencia.
- El worker procesa en orden por conexión; el rendimiento se escala con réplicas. Hay que medirlo en la fase 2 (objetivo inicial: ≥ 500 mensajes/s por réplica en local).
- Los triggers de inmutabilidad obligan a corregir errores con **nuevos** registros (revalidación, eventos), nunca editando: es lo esperado en un sistema metrológico.

## Pendiente

- **Fin de arranque**: que el firmware publique en `status`, al arrancar, el último `sample_sequence` tomado en el arranque anterior, para detectar las pérdidas finales de un arranque. Se decide junto con el ACK de aplicación (ADR-002, Pendiente).
- ADR de autenticación: login (sesión o JWT), credenciales MQTT por nodo y su rotación.
- Política de retención y copias de seguridad (reutilizar `scripts/postgres_backup.py` de E-NOSE).
