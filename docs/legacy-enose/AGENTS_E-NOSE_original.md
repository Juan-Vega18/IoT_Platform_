# E-NOSE SERVER — AGENTS.md

## 0. Scope

This document defines the engineering, architectural, scientific, and metrological rules for the **E-NOSE Phase II server**, repository/folder:

`E_NOSE_SERVER_CODE`

It is intended to be loaded as persistent project context by **Codex and GitHub Copilot**.

The server is not a generic web application. It is part of a **metrology-oriented experimental data acquisition system** whose primary responsibility is to preserve, validate, store, expose, and monitor observations produced by ESP32 acquisition nodes.

---

# 1. Project Context

## 1.1 Scientific project

Project: **E-NOSE Phase II**

The ESP32 nodes are metrological acquisition nodes using commodity MOS gas sensors and environmental sensors.

The firmware is responsible for:

- acquiring measurements;
- preserving primary observations;
- documenting acquisition context;
- constructing the JSON telemetry message;
- transmitting telemetry through MQTT.

The firmware is NOT responsible for:

- filtering;
- environmental compensation;
- statistical analysis;
- machine learning;
- classification;
- feature extraction intended for final analysis.

Post-acquisition processing belongs on the server/analysis side.

The server must therefore preserve the distinction between:

1. primary observations;
2. acquisition context;
3. device/system state;
4. server-generated metadata;
5. derived/processed quantities.

Do not silently overwrite one category with another.

---

# 2. Main Objective of This Server

The server has four core responsibilities:

1. **Receive telemetry JSON from ESP32 nodes through MQTT.**
2. **Persist telemetry reliably in PostgreSQL.**
3. **Expose current and historical information to a separate frontend.**
4. **Perform only simple, explicitly defined server-side calculations needed for monitoring.**

The server should remain intentionally simple.

Do NOT introduce unnecessary distributed infrastructure, microservices, queues, caches, or complex processing frameworks unless a documented requirement demonstrates that they are necessary.

---

# 3. Experimental Scale

Current target deployment:

- Nodes: **5**
- Sampling rate: approximately **0.2 Hz per node**
- Approximate aggregate rate: **1 message/second**
- Campaign duration: approximately **2 months**
- Current JSON size: approximately **4.2 KB/message**
- Estimated telemetry volume: approximately **5,184,000 messages**
- Estimated raw JSON transfer volume: approximately **21 GB**

The sampling frequency may be changed later.

The system should therefore be designed for the current 5-node/0.2-Hz experiment without unnecessary overengineering, while allowing modest future growth.

---

# 4. Architectural Principle

## Preserve first. Process later.

The server must never destroy or silently modify the original observation received from the node.

Conceptually:

ESP32
→ MQTT
→ Receiver
→ Validation
→ Persistence
→ Derived/monitoring calculations
→ API / real-time frontend

The original telemetry must remain recoverable.

Invalid or suspicious data should normally be **flagged and retained**, not silently deleted.

---

# 5. High-Level Architecture

Current target architecture:

```text
ESP32 NODE 001 ─┐
ESP32 NODE 002 ─┤
ESP32 NODE 003 ─┤
ESP32 NODE 004 ─┤
ESP32 NODE 005 ─┘
        │
        │ MQTT / TLS
        ▼
   HiveMQ Cloud
        │
        ▼
 MQTT Subscriber / Receiver
        │
        ▼
 JSON Validation
        │
        ├── duplicate detection
        ├── sequence consistency
        ├── basic integrity checks
        └── simple derived values
        │
        ▼
   PostgreSQL
        │
        ├── persistent measurements
        ├── node state
        └── events
        │
        ▼
      FastAPI
        │
        ├── REST API
        └── WebSocket / real-time stream
        │
        ▼
   Separate Frontend
```

The frontend must NOT connect directly to HiveMQ.

The backend is the authoritative application layer between MQTT and the frontend.

---

# 6. Technology Decisions

## 6.1 Backend framework — FastAPI

**Decision: ACCEPTED**

Use **FastAPI** for:

- REST API;
- WebSocket endpoints;
- HTTP health/status endpoints;
- API schema/documentation;
- integration with Pydantic models.

Reasoning:

- Python-based and compatible with the project workflow;
- strong typed request/response models;
- Pydantic validation fits the telemetry JSON;
- native WebSocket support;
- automatic API documentation;
- sufficient performance by a very large margin for approximately 1 message/second.

Do not introduce Flask unless this decision is explicitly revisited.

---

## 6.2 Database — PostgreSQL

**Decision: ACCEPTED**

Use **PostgreSQL** as the persistent source of truth.

Reasons:

- approximately 5.2 million observations over the planned campaign;
- structured temporal queries;
- indexes;
- uniqueness constraints;
- transactional persistence;
- event storage;
- node status queries;
- support for JSON/JSONB;
- suitable for future analytical queries.

SQLite is not the target production database for this experiment.

### 6.2.1 Current PostgreSQL implementation

The current implementation is in:

```text
src/enose_server/repository/postgres.py
```

It uses the asynchronous `asyncpg` driver and implements the same
`TelemetryRepository` protocol used by the local in-memory repository. The
application selects the repository at startup:

```text
DATABASE_ENABLED=false  -> InMemoryTelemetryRepository
DATABASE_ENABLED=true   -> PostgresTelemetryRepository
```

The default remains `false` so tests and local frontend work do not require a
running database. `APP_ENV=production` rejects this mode before startup.
PostgreSQL is enabled through environment variables, never by embedding
credentials in source code:

```dotenv
DATABASE_ENABLED=true
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE
DATABASE_MIN_POOL_SIZE=1
DATABASE_MAX_POOL_SIZE=5
```

`DATABASE_URL` is consumed by `asyncpg.create_pool()`. The pool is opened in
the FastAPI lifespan before MQTT starts and is closed when the application
shuts down. A failed connection prevents the application from claiming that
it started successfully.

The connection URL must include the PostgreSQL role and password explicitly.
Do not use `postgresql://localhost/enose` for password-authenticated local
setup: when the role is omitted, the driver may fall back to the macOS user
name (for example `juanvega`) and PostgreSQL can reject the login with an
unexpected role. Use the role that was created in PostgreSQL:

```dotenv
DATABASE_URL=postgresql://ROLE:PASSWORD@localhost:5432/enose
```

For example, if the PostgreSQL role is `juanvega`:

```dotenv
DATABASE_URL=postgresql://juanvega:LOCAL_PASSWORD@localhost:5432/enose
```

Replace `LOCAL_PASSWORD` locally. Never commit the real password or place it
in this document.

On startup, the repository executes the schema definition and applies
idempotent versioned migrations through the `schema_migrations` table. The
current migration ensures that `device_timestamp` is nullable in both
`measurements` and `message_instances`. This is a minimal bootstrap migration
layer; broader production schema evolution still requires explicit reviewed
migrations.

#### PostgreSQL schema requirement for missing device time

The `device_timestamp` column MUST allow `NULL` in both `measurements` and
`message_instances`. This is a permanent schema requirement for all future
table creation and database setup, not an optional backlog-specific behavior.

When a telemetry payload has an explicitly empty `time.timestamp_utc`, the
server stores `NULL` only in the structured `device_timestamp` column and
preserves the complete payload, including the original empty string, in
`JSONB`. The server-generated `server_received_at` remains `NOT NULL` and is
never used to replace the missing device timestamp.

For an existing database created with an earlier schema, the versioned startup
migration aligns both columns automatically. If an operator must perform the
alignment manually before starting an older application version, use:

```sql
ALTER TABLE measurements
ALTER COLUMN device_timestamp DROP NOT NULL;

ALTER TABLE message_instances
ALTER COLUMN device_timestamp DROP NOT NULL;
```

This alignment does not reconstruct timestamps or modify historical payloads.

The current tables are:

### `measurements`

This is the historical measurement table and the persistent source of truth.
It stores:

- `node_id`, `boot_counter`, and `sample_sequence`: logical observation identity;
- `device_timestamp`: timestamp generated by the ESP32;
- `server_received_at`: timestamp generated by the server;
- `topic`: MQTT topic used for reception traceability;
- `payload`: complete validated telemetry payload as `JSONB`.

The unique constraint on `(node_id, boot_counter, sample_sequence)` prevents a
duplicate observation from being inserted. The original payload is retained;
the server does not replace missing values, rewrite device timestamps, or
apply scientific processing.

### `message_instances`

This is the per-reception integrity table. It stores every ingested telemetry
instance, including duplicates and non-ideal ordering scenarios, while still
preserving the canonical uniqueness of `measurements`.

It stores:

- the same logical identity and timestamps used by `measurements`;
- the complete payload as `JSONB`;
- `ingestion_status` in a constrained set:
  `accepted`, `duplicated`, `sequence_gap`, `out_of_order`;
- `canonical_measurement_id` referencing `measurements.id` when a canonical row
  exists for the logical identity;
- `details` as `JSONB` for contextual metadata such as sequence transitions.

This table is the audit trail for ingestion behavior and supports monitoring of
quality-of-transmission conditions without deleting or rewriting observations.

### Interpretation of `out_of_order`

`out_of_order` is a transport-order classification, not a scientific quality
classification.

For a fixed `(node_id, boot_counter)`, a message is marked `out_of_order` when
its `sample_sequence` is less than or equal to the latest sequence already
persisted for that boot at the moment it is received by the server.

This means the message arrived later than newer samples in server reception
order (`server_received_at`). It does **not** mean the sample is invalid and it
does **not** justify deleting or modifying the observation.

Query guidance:

- For scientific time-series and metrological analysis, order by
  `device_timestamp` and/or `sample_sequence`.
- For transport/connectivity diagnostics, order by `server_received_at` and
  inspect `ingestion_status` together with event logs.

### `nodes`

This is a current-state projection for efficient dashboard queries. It stores
the last accepted payload and its node identity, sequence, and reception time.
It prevents the frontend from scanning millions of historical measurements to
answer a current-state question. An out-of-order observation is still saved in
`measurements`, but it cannot move this projection backwards by boot or
sequence.

### `events`

This is the ingestion diagnostics table. The current repository records:

- `DUPLICATE_MESSAGE` when the unique observation identity already exists;
- `SAMPLE_SEQUENCE_GAP` when the newest sequence for a boot is followed by a
  higher sequence with missing values between them.
- `OUT_OF_ORDER_MESSAGE` when a message is accepted but arrives with sequence
  lower than or equal to the latest seen sequence for the same boot.

This event indicates late delivery/reordering in transport, not automatic
measurement invalidity.

The received measurement is retained in both cases where applicable. The
event details are stored as `JSONB` so the diagnostic context remains
structured and queryable.

The `delivery` payload section does not change this identity or classification
logic. A repeated `BACKLOG` observation with the same identity is handled as a
duplicate in the same way as a repeated `LIVE` observation. A previously
unpersisted older `BACKLOG` observation is retained and may be classified as
`out_of_order`; it does not move the current node projection backwards.

### Persistence transaction

Each valid telemetry message is processed in one PostgreSQL transaction:

```text
read previous sequence
   -> insert measurement with duplicate protection
  -> classify ingestion status (accepted/duplicated/sequence_gap/out_of_order)
  -> persist full reception in message_instances
  -> record diagnostic event when required
   -> update current node projection
commit
```

If the transaction fails, the message is not reported as persisted and the
failure remains visible through application logging. The WebSocket broadcast
occurs only after `repository.save()` returns successfully.

### Local VS Code operation

The supported local workflow is:

1. Start PostgreSQL. Confirm that the PostgreSQL service is running before
  starting the application.
2. Create a local database and user, for example from the VS Code integrated
  terminal with `psql postgres`:

  ```sql
  CREATE USER enose WITH PASSWORD 'LOCAL_PASSWORD';
  CREATE DATABASE enose OWNER enose;
  ```

  `LOCAL_PASSWORD` is a placeholder and must be replaced locally. It must
  never be written to `AGENTS.md`, committed source code, or documentation.
3. Create a local environment file from the example:

  ```text
  cp .env.example .env
  ```

4. Configure `.env` with the local PostgreSQL connection. During the first
  database-only test, MQTT can remain disabled:

  ```dotenv
  DATABASE_ENABLED=true
  DATABASE_URL=postgresql://ROLE:LOCAL_PASSWORD@localhost:5432/enose
  DATABASE_MIN_POOL_SIZE=1
  DATABASE_MAX_POOL_SIZE=5
  MQTT_ENABLED=false
  ```

  `ROLE` must be the PostgreSQL user whose password was configured. If the
  server error says `password authentication failed for user "juanvega"`,
  inspect `DATABASE_URL`: it is probably missing the explicit role. Do not
  assume that the macOS login name is the database role.

5. In the VS Code integrated terminal, install the project and its development
  dependencies:

  ```text
  ./.venv/bin/python -m pip install -e '.[dev]'
  ```

  This installs `asyncpg`, the asynchronous PostgreSQL driver used by the
  repository.
6. Start the server from the project root:

  ```text
  ./.venv/bin/python -m enose_server.main
  ```

  The application opens the PostgreSQL pool and creates the initial schema
  before MQTT is started. If the database connection fails, startup fails;
  the application must not report successful PostgreSQL operation.
7. Check the health endpoint in a browser or with an HTTP client:

  ```text
  http://127.0.0.1:8000/api/health
  ```

  With PostgreSQL enabled, the response should contain:

  ```json
  {"status": "ok", "mode": "postgresql"}
  ```

8. After the database-only test succeeds, set `MQTT_ENABLED=true` and provide
  the MQTT connection settings to test the complete telemetry path.

VS Code is only the development interface in this workflow. The application
connects to PostgreSQL through `DATABASE_URL`; the frontend connects to
FastAPI, not directly to PostgreSQL. A database viewer extension is optional
and must not become part of the runtime architecture.

The connection flow is:

```text
PostgreSQL <- asyncpg pool <- FastAPI repository <- MQTT ingestion
                              -> WebSocket/frontend
```

The frontend never connects directly to PostgreSQL. A PostgreSQL viewer
extension in VS Code may be used to inspect tables, but it is only a
development convenience and is not part of the runtime architecture.

Do not commit `.env`, passwords, connection strings containing passwords, or
database dumps with credentials.

---

## 6.3 MQTT broker — HiveMQ Cloud

**Decision: PROVISIONAL**

Current broker: **HiveMQ Cloud**.

Existing topic convention:

```text
enose/{E_NOSE_NODE_ID}/telemetry
```

Each node has its own topic.

Do not migrate to another broker unless a documented comparison demonstrates a clear advantage in:

- cost;
- data allowance;
- availability;
- reliability;
- latency;
- security;
- operational simplicity.

The current JSON size and expected campaign volume must be considered when evaluating broker limits.

---

# 7. MQTT Receiver

The MQTT receiver is a backend component responsible only for receiving messages and passing them through the ingestion pipeline.

It must NOT:

- build JSON;
- rewrite the node payload;
- perform scientific filtering;
- replace device timestamps;
- discard suspicious observations silently.

The receiver should capture server-side reception time as soon as practical.

---

# 8. Message Identity and Duplicate Detection

A telemetry observation is uniquely identified by:

```text
node.id
+
node.boot_counter
+
sampling.sample_sequence
```

Logical unique key:

```text
(node_id, boot_counter, sample_sequence)
```

Example:

```json
{
  "node": {
    "id": "node-001",
    "boot_counter": 12
  },
  "sampling": {
    "sample_sequence": 4812
  }
}
```

This observation is uniquely identified as:

```text
node-001 / boot 12 / sequence 4812
```

## Duplicate rule

If the same three fields are received again:

- DO NOT insert another measurement row.
- DO record a server event such as `DUPLICATE_MESSAGE`.

The duplicate event is useful for system diagnostics and auditability.

Database uniqueness constraints should enforce this rule as a second line of defense.

---

# 9. Sample Sequence Integrity

`sample_sequence` represents the acquisition sequence generated by the node.

Example:

```text
4812
4813
4814
4817
```

This indicates a possible gap:

```text
4815
4816
```

The server must:

1. detect the discontinuity;
2. retain the received observation;
3. record an event;
4. make the event available for monitoring/API queries.

Suggested event:

```text
SAMPLE_SEQUENCE_GAP
```

The server must NOT fabricate missing samples.

The server must NOT interpolate missing samples during ingestion.

The server must NOT delete the observation following the gap.

---

# 10. Ordering

Do not physically reorder or rewrite incoming measurements.

Store the relevant temporal/sequence information independently.

Each measurement should retain at least:

- node sample sequence;
- node-generated timestamp;
- server reception timestamp.

Queries may later order observations by:

- device acquisition time;
- sample sequence;
- server reception time.

The database must preserve the distinction.

---

# 11. Device Time vs Server Time

The ESP32 generates its own acquisition timestamp using its NTP/time subsystem.

The server must independently generate:

```text
server_received_at
```

These are different quantities.

Do NOT replace:

```text
device_timestamp
```

with:

```text
server_received_at
```

Both should be retained.

This allows later analysis of:

- network latency;
- communication delays;
- timestamp consistency;
- connectivity problems;
- system behavior.

Potential derived quantity:

```text
server_received_at - device_timestamp
```

This is a server-side diagnostic, not a replacement for the measurement timestamp.

---

# 12. JSON Validation

The server must validate incoming telemetry against the agreed JSON contract/schema.

Validation should check:

- required top-level fields;
- field types;
- required nested structures;
- expected sensor structures;
- expected identifiers;
- allowed enumerations where defined;
- numeric ranges where scientifically justified;
- protocol/schema version.

Use Pydantic models or an equivalent explicit schema mechanism.

Validation errors must be observable and logged/recorded appropriately.

Do NOT silently coerce scientifically meaningful invalid values.

Examples:

- missing value ≠ zero;
- `null` ≠ zero;
- invalid sensor value ≠ automatically corrected value.

## Firmware Telemetry Issues To Resolve

The following telemetry problems were observed during direct ESP32 testing.
They belong to the firmware acquisition/reporting system and must not be
silently corrected by the backend.

### `reset_reason` reporting repaired

The firmware now reports the reset reason correctly. Recent payloads contain
`node.reset_reason: "power_on"` as expected for the observed boot. The backend
continues to preserve this field exactly. Additional reset scenarios may still
be verified during future firmware testing, but `UNKNOWN` is no longer the
current known behavior.

### Device health reporting remains pending

The device-health reporting implementation, including the meaning and reliable
publication of `device_health.mqtt_connected`, is not complete. The backend
must preserve the received boolean without rewriting it and must not use it as
sole proof of MQTT connectivity. Connectivity analysis should cross-check the
field against message reception, broker/client logs, and server timestamps.

### OPEN: `time.timestamp_utc` is empty in backlog telemetry

During direct ESP32 testing, MQTT publications identified as backlog arrived
with an empty string in `time.timestamp_utc`:

```text
payload.time.timestamp_utc
input_value=''
Input should be a valid datetime or date
```

This is expected when the ESP32 sends backlog observations after operating
without Wi-Fi: NTP cannot synchronize without Wi-Fi, so the device timestamp
may remain empty. The MQTT broker and subscriber still receive the complete
publication. The affected raw payloads should be inspected together with
`time.ntp_synced`, `time.unix_epoch_s`, and `time.last_sync_epoch_s`.

Current backend behavior for an empty timestamp:

- Pydantic accepts the explicit empty string as the representation of a
  missing device timestamp; other invalid timestamp values remain rejected.
- The complete payload is preserved in `JSONB` without replacing the empty
  string.
- The structured `device_timestamp` columns in `measurements` and
  `message_instances` receive `NULL` for this case. `server_received_at`
  remains populated independently.
- Historical measurement queries exclude rows whose structured
  `device_timestamp` is `NULL`; this prevents them from entering time-based
  charts while retaining the payload for explicit inspection.
- This project does not reconstruct missing device times. Future analysis may
  use `uptime_ms`, `unix_epoch_s`, `last_sync_epoch_s`, and the preserved
  payload to investigate or reconstruct them, subject to the documented
  assumption that a short Wi-Fi outage did not interrupt node power.
- No backlog-specific migration or time-reconstruction process is part of the
  current implementation.

The server must not silently replace an empty device timestamp with server
time. Any future firmware decision about timestamp behavior when NTP is
unavailable must preserve the distinction between device time and server
reception time.

These are firmware telemetry-quality issues, not PostgreSQL persistence errors.
The server should retain the observations and make the discrepancy traceable.

---

# 13. JSON Blueprint / Contract

The backend must treat the ESP32 JSON structure as a formal interface contract.

The current JSON architecture contains major conceptual sections such as:

```text
schema_version
message_type
node
time
sampling
adc
mq
environment
device_health
connectivity
```

The exact current JSON schema is defined separately and must be consulted before modifying ingestion code.

Do not invent fields because they seem useful.

Do not remove fields from the validation model without explicitly revising the protocol contract.

---

# 14. Original JSON Preservation

The original JSON payload must be preserved in the database.

The database design must distinguish:

1. structured fields used for efficient queries;
2. original/raw payload used for traceability.

Do not use CSV as the primary database.

Do not use JSONL as the primary database.

JSONL/CSV may be implemented later as an **export format** for:

- analysis;
- backup;
- data exchange;
- reproducibility;
- Python notebooks.

PostgreSQL is the authoritative storage layer.

---

# 15. JSONB vs Raw JSON

This decision is currently **OPEN** and must not be assumed.

Possible approaches:

### Option A
Store parsed/structured fields + `JSONB`.

### Option B
Store structured fields + exact raw JSON text.

### Option C
Store structured fields + both JSONB and exact raw payload.

Before finalizing this decision, evaluate:

- storage size;
- query performance;
- exact preservation requirements;
- backup size;
- indexing requirements;
- reproducibility.

Do not make this decision solely from assumptions about file size.

---

# 16. Database Conceptual Model

The database should conceptually contain at least:

## `nodes`

Represents the current known state and identity of each node.

Potential fields:

```text
id
node_id
alias
firmware
first_seen
last_seen
status
last_sample_sequence
last_boot_counter
last_device_timestamp
last_rssi
last_wifi_status
last_mqtt_status
```

This table is intended for fast current-state queries.

---

## `measurements`

Represents telemetry observations.

Conceptually:

```text
id
node_id
boot_counter
sample_sequence
device_timestamp
server_received_at
payload
structured measurement fields
```

A unique constraint should exist on:

```text
(node_id, boot_counter, sample_sequence)
```

The exact schema is still to be designed.

---

## `events`

Represents system/ingestion events.

Potential events include:

```text
NODE_CONNECTED
NODE_DISCONNECTED
NODE_SILENT
DUPLICATE_MESSAGE
SAMPLE_SEQUENCE_GAP
JSON_VALIDATION_ERROR
MQTT_ERROR
DATABASE_ERROR
```

The exact event taxonomy remains an open architectural decision.

---

# 17. Node Connectivity and "Disconnected" State

The server must monitor node activity.

There are two distinct concepts:

### MQTT connection state

The broker/client can indicate connection/disconnection events.

### Node silence

The server can infer that a node stopped publishing if no telemetry arrives within an expected interval.

These should not automatically be treated as the same event.

For approximately 0.2 Hz:

```text
expected interval ≈ 5 seconds
```

A configurable timeout should be used rather than hard-coding an arbitrary value.

Example conceptual state:

```text
ONLINE
SILENT
DISCONNECTED
UNKNOWN
```

Exact state machine is still to be designed.

The server should record important transitions in `events`.

---

# 18. Current Node State

The frontend must be able to obtain the current state of all five nodes efficiently.

Do NOT require the frontend to scan millions of historical measurements every time it wants:

> "Is NODE_003 online?"

Maintain a current node-state representation.

The frontend should be able to obtain:

- online/offline/silent state;
- last seen;
- last sample sequence;
- boot counter;
- RSSI;
- WiFi status;
- MQTT status;
- latest relevant sensor values;
- other explicitly selected health parameters.

---

# 19. Real-Time Frontend Requirements

The frontend will be developed separately.

The backend must support:

### Global view

Display all five nodes simultaneously.

### Node-specific view

Open an individual node and inspect its parameters.

### Real-time values

Show selected telemetry values as messages arrive.

### Historical graphs

Query PostgreSQL for:

- sensor vs time;
- node vs time;
- selected measurement ranges;
- selected environmental parameters.

### Node health

Display relevant values already reported by the JSON, such as:

- WiFi state;
- MQTT state;
- RSSI;
- uptime;
- other explicitly selected health fields.

The frontend does NOT need to display every JSON field.

The list of frontend-visible parameters will be specified later.

---

# 20. Real-Time Transport

**Decision: ACCEPTED IN PRINCIPLE**

Use WebSockets from FastAPI to the frontend for real-time updates.

Conceptually:

```text
ESP32
  ↓
HiveMQ
  ↓
MQTT receiver
  ↓
PostgreSQL
  ↓
WebSocket
  ↓
Frontend
```

The frontend should not connect directly to HiveMQ for the primary monitoring path.

The backend remains the application authority.

---

# 21. Telegram Event Notifications

**Decision: IMPLEMENTED, OPTIONAL**

Telegram is an optional notification sink for events that are already
generated, persisted, and passed to `broadcast_events(events)`. It does not
detect events, create a second event taxonomy, query PostgreSQL, or modify the
original event object.

The integration is implemented in:

```text
src/enose_server/telegram_service.py
```

`TelegramNotifier` sends existing event data through the Telegram Bot API
using a reusable asynchronous `httpx.AsyncClient` and `parse_mode=HTML`.
Network errors, HTTP errors, and Telegram API rejection responses are logged
and contained inside the notifier. They must never block MQTT ingestion,
WebSocket delivery, PostgreSQL transactions, or server startup/shutdown.

## 21.1 Event selection

`main.broadcast_events()` remains the single integration point. Telegram is
scheduled only inside the existing filter:

```python
if event.get("event_type") in REALTIME_EVENT_TYPES:
```

The authorized real-time event types are defined only in
`src/enose_server/sensor_events.py`:

```text
SENSOR_DISCONNECTED
SENSOR_CONNECTED
NODE_BACKLOG
NODE_LIVE
NODE_DISCONNECTED
```

Do not duplicate or redefine `REALTIME_EVENT_TYPES`. Do not modify
`sensor_states()`, transition detection, node-state logic, repository
persistence, or event generation to support Telegram.

After the WebSocket broadcast, the notifier is started with:

```python
asyncio.create_task(telegram_notifier.send_event(event))
```

The call is deliberately not awaited from the telemetry ingestion path.

## 21.2 Configuration

The settings are defined in `src/enose_server/config.py` and loaded from the
existing `.env` mechanism:

```dotenv
TELEGRAM_ENABLED=false
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

Rules:

- `TELEGRAM_ENABLED=false` disables all sends.
- A missing token or chat ID disables Telegram safely, even when enabled.
- Telegram configuration must never prevent FastAPI from starting.
- Real bot tokens and chat IDs must not be committed to `.env.example`,
  source code, or this document.

`httpx` is a runtime dependency because the notifier is part of the server,
not only a development/test helper.

## 21.3 Message contract

Messages are formatted from fields already present in each event:

```text
node_id
event_type
occurred_at
details
```

When available, the message may include the node alias, disconnected or
recovered sensors, reason, delivery type, boot counter, sample sequence,
server/device timestamps, and other existing detail values. Missing values are
omitted; the notifier must not invent telemetry or event fields.

The formatter uses HTML escaping before sending text to Telegram. Event
meaning and identity remain unchanged between WebSocket and Telegram. A
Telegram notification is an observation of an existing persisted event, not a
delivery acknowledgment or a new persistence state.

## 21.4 Lifecycle and testing

The reusable HTTP client is created during FastAPI lifespan startup and closed
during shutdown. `send_event()` also handles lazy initialization so isolated
callers/tests remain safe.

Tests and local startup must work with Telegram disabled and without token/chat
configuration. Validation should confirm that:

1. the server starts with `TELEGRAM_ENABLED=false`;
2. missing Telegram configuration does not affect startup;
3. WebSocket broadcasts remain unchanged;
4. only events in `REALTIME_EVENT_TYPES` create Telegram tasks;
5. HTTP/network exceptions are logged and do not escape `send_event()`.

# 22. Server-Side Calculations

The server may perform simple calculations needed for:

- dashboard display;
- node status;
- basic diagnostics;
- simple derived monitoring quantities.

However:

**Do NOT introduce scientific preprocessing unless explicitly specified.**

The following are not automatically allowed during ingestion:

- filtering;
- smoothing;
- EMA;
- compensation;
- normalization;
- feature extraction;
- classification;
- machine learning.

Scientific processing must remain reproducible and explicitly versioned.

If a future derived quantity is added, preserve the original observation.

---

# 22. Offline Storage / Server Failure

Future requirement:

If the server becomes unavailable, the ESP32 should eventually be capable of buffering measurements locally in flash and performing a bulk upload after recovery.

**This is NOT part of the current implementation.**

Current preliminary campaign strategy:

- prioritize server stability;
- prioritize ESP32 stability;
- do not implement flash buffering yet;
- validate the basic end-to-end pipeline first.

Do not implement offline flash synchronization unless explicitly requested.

---

# 23. Security

The monitoring page is private.

Current security requirements are intentionally minimal.

Nevertheless:

- MQTT credentials/secrets must never be committed to Git;
- database passwords must never be committed;
- API secrets must never be hard-coded;
- environment variables should be used for secrets;
- TLS should be used for MQTT where supported;
- `.env` files containing secrets must be excluded from version control.

Do not place credentials in `AGENTS.md`.

---

# 24. Logging

The server should have useful operational logs for:

- startup;
- MQTT connection;
- MQTT disconnection;
- message reception errors;
- validation errors;
- duplicate messages;
- sequence gaps;
- database errors;
- node state transitions.

Logging is for operational observability.

Do not confuse application logs with the scientific measurement database.

The database remains the source of truth for telemetry and registered events.

---

# 25. Error Handling Principle

Errors should be explicit.

Do NOT:

- silently ignore malformed messages;
- silently replace missing values;
- silently drop database failures;
- silently reconnect forever without recording the event;
- silently discard sequence gaps.

Whenever possible:

```text
detect
→ record
→ expose
→ recover
```

---

# 26. No Unnecessary Infrastructure

For the current experiment, DO NOT introduce without explicit justification:

- Redis;
- Celery;
- Kafka;
- RabbitMQ;
- Kubernetes;
- Docker orchestration;
- microservices;
- distributed caches;
- separate message queues;
- TimescaleDB;
- complex event-streaming infrastructure.

The expected load is approximately:

```text
1 message/second
```

The primary engineering challenge is data integrity and traceability, not throughput.

Additional infrastructure may be introduced only after a measurable requirement is identified.

---

# 27. Coding Philosophy

Code should be:

- modular;
- explicit;
- typed;
- testable;
- easy to understand;
- minimally coupled;
- scientifically conservative.

Prefer simple code over clever abstractions.

Do not create abstractions solely because they are architecturally fashionable.

Every non-trivial component should have a clear responsibility.

---

# 28. Separation of Responsibilities

Recommended conceptual separation:

```text
mqtt/
    receives MQTT messages

ingestion/
    validates and interprets incoming messages

database/
    persists and retrieves data

events/
    registers important system events

realtime/
    broadcasts current updates

api/
    exposes HTTP/WebSocket endpoints

models/
    defines data structures

config/
    application configuration

tests/
    validation and reliability tests
```

The exact directory structure may evolve.

The principle must remain:

> MQTT reception, validation, persistence, API, and frontend transport are separate concerns.

---

# 29. API Design

The exact API contract is currently OPEN.

Likely conceptual endpoints include:

```text
GET /api/nodes
GET /api/nodes/{node_id}
GET /api/nodes/{node_id}/history?page={n}&page_size={<=50}&range_window={1d|3d|7d|15d|30d|max}
GET /api/nodes/{node_id}/history/{instance_id}/payload
GET /api/nodes/{node_id}/payload-at?timestamp={ISO-8601}
GET /api/nodes/{node_id}/events
GET /api/events

WS /ws
```

Do not implement additional endpoints without a clear frontend or engineering requirement.

API responses should be typed and documented.

---

# 30. Architectural Decisions Still OPEN

The following decisions must be explicitly resolved before implementation is considered complete:

1. Exact HiveMQ plan and cost/traffic limits.
2. Exact JSON size reduction strategy.
3. MQTT Python client/library.
4. Pydantic schema organization.
5. PostgreSQL table schema.
6. Exact `payload` storage strategy.
7. JSONB vs raw JSON vs both.
8. Database indexes.
9. Event taxonomy.
10. Node state machine.
11. Silence timeout.
12. API schema.
13. WebSocket message schema.
14. Frontend-visible telemetry subset.
15. Backup strategy.
16. Deployment strategy.
17. Database retention policy.
18. Server health monitoring.
19. Authentication/access control for the private frontend.

Do not silently make permanent architectural decisions for these items.

When implementation requires one of them, either:

- use a clearly documented temporary choice; or
- ask for/derive a decision from the project owner.

---

# 31. Metrological Principles

This server is part of a metrology-oriented experimental system.

Therefore:

### Principle 1 — Traceability

Every observation should be traceable to:

- node;
- boot;
- sample sequence;
- device timestamp;
- acquisition context;
- original payload.

### Principle 2 — Data preservation

Original observations must remain recoverable.

### Principle 3 — No silent correction

Suspicious data should be identified, not silently corrected.

### Principle 4 — Reproducibility

Derived values should be reproducible from preserved observations and documented algorithms.

### Principle 5 — Separation of acquisition and analysis

Acquisition data and later analytical processing must remain conceptually distinct.

### Principle 6 — Explicit uncertainty/quality decisions

Do not invent quality scores or scientific validity criteria without documented justification.

A network problem is not automatically a chemical measurement failure.

An RSSI of -85 dBm is an observation about communication conditions, not automatically a "bad measurement."

---

# 32. Important Distinction: System Health ≠ Measurement Quality

The server may report:

```text
RSSI
WiFi state
MQTT state
heap
uptime
NTP state
```

These describe system operation.

They must not automatically be converted into a claim that the chemical measurement is valid or invalid.

For example:

```text
LOW_RSSI
```

means:

> communication conditions were poor.

It does NOT automatically mean:

> the sensor measurement is scientifically invalid.

Any future measurement-quality criterion must be justified independently.

---

# 33. Testing Requirements

Before a longitudinal deployment, the backend should be tested against at least:

### Valid message

Expected behavior:

```text
validate
→ store
→ update node state
→ broadcast
```

### Duplicate message

```text
detect
→ do not duplicate measurement
→ record event
```

### Sequence gap

```text
detect
→ retain received measurement
→ record event
```

### Out-of-order message

```text
retain
→ preserve timestamps/sequence
→ do not rewrite historical observations
```

### Invalid JSON

```text
reject from measurement table
→ record validation event
```

### MQTT disconnect

```text
record event
→ reconnect
→ continue ingestion
```

### Node silence

```text
detect after configured timeout
→ update node state
→ record event
```

### Database failure

The failure must be explicit and observable.

Do not report successful persistence if the database transaction failed.

---

# 34. Development Order

Do NOT start by building the dashboard.

Recommended implementation order:

```text
1. Project structure
2. Configuration management
3. MQTT connection
4. Receive one JSON
5. JSON schema validation
6. PostgreSQL connection
7. Persist one valid observation
8. Duplicate protection
9. Sequence-gap detection
10. Event storage
11. Node current-state tracking
12. FastAPI REST API
13. WebSocket real-time stream
14. Basic frontend integration
15. Reliability tests
16. Multi-node test
17. Long-duration preliminary test
```

Only after the ingestion/persistence path is reliable should frontend complexity increase.

---

# 35. Current Non-Goals

The current server is NOT responsible for:

- machine learning;
- odor classification;
- advanced statistical analysis;
- environmental compensation;
- sensor drift correction;
- sensor aging models;
- automated recalibration;
- feature extraction;
- experimental conclusions;
- automatic deletion of bad data;
- flash synchronization from ESP32.

These belong to later phases unless explicitly changed.

---

# 36. Decision Documentation

Major architecture decisions must be documented as ADRs.

Recommended location:

```text
docs/architecture/decisions/
```

Suggested naming:

```text
ADR-001-mqtt-broker.md
ADR-002-backend-framework.md
ADR-003-database.md
...
```

Each ADR should contain:

```text
# ADR-NNN — Title

Status:
Context:
Problem:
Decision:
Alternatives considered:
Technical justification:
Metrological justification:
Consequences:
Date:
```

Do not document decisions as arbitrary preferences.

Whenever practical, explain both:

1. engineering rationale;
2. metrological/scientific rationale.

---

# 37. Instructions for Codex and GitHub Copilot

When modifying this repository:

1. Read this `AGENTS.md` first.
2. Inspect the existing implementation before creating new modules.
3. Do not assume an undecided architectural choice is finalized.
4. Do not modify the JSON contract without explicit instruction.
5. Do not silently discard telemetry.
6. Do not silently alter timestamps.
7. Do not silently change sample identity.
8. Do not introduce scientific processing during ingestion.
9. Preserve original observations.
10. Prefer small, testable changes.
11. Add tests for reliability-critical behavior.
12. Keep secrets out of source control.
13. Do not add unnecessary dependencies.
14. Explain significant architectural changes.
15. If an implementation choice conflicts with this document, stop and identify the conflict instead of silently overriding the project architecture.

---

# 38. Source of Truth Hierarchy

When instructions conflict, use this hierarchy:

```text
1. Explicit project-owner decision
2. Current JSON/protocol contract
3. Current ADRs
4. AGENTS.md
5. Existing implementation
6. General engineering conventions
```

Do not treat existing code as automatically correct.

Existing code may contain temporary implementation choices that have not yet been formally accepted.

---

# 39. Current Project Status

At the beginning of server implementation:

- ESP32 telemetry JSON exists and is being transmitted through MQTT.
- HiveMQ is already being used.
- MQTT topics are defined per node.
- Approximately 5 nodes are planned.
- Sampling is approximately 0.2 Hz/node.
- Longitudinal campaign target is approximately 2 months.
- PostgreSQL is selected.
- FastAPI is selected.
- Real-time frontend is planned.
- WebSocket-based real-time delivery is the current architectural direction.
- ESP32 flash buffering is deferred.
- Exact database schema is not yet finalized.
- Exact API contract is not yet finalized.
- Exact frontend telemetry subset is not yet finalized.
- Exact JSON size-reduction strategy is not yet finalized.

The system should be implemented incrementally and validated before the two-month campaign.

---

# 40. Implemented Baseline

The current local implementation includes the following behavior:

## Telemetry contract

`src/enose_server/models/telemetry.py` defines the ESP32 payload with typed Pydantic models for:

```text
schema_version
message_type
node
time
sampling
adc
mq
environment
device_health
connectivity
```

The payload may include the delivery context:

```json
"delivery": {
  "type": "LIVE"
}
```

`delivery.type` is explicitly validated as either `LIVE` or `BACKLOG`. `LIVE`
identifies the normal approximately 0.2 Hz stream. `BACKLOG` identifies a
previously buffered observation sent after node Wi-Fi recovery, potentially in
a bulk transmission at a theoretical rate of approximately 10 Hz while the
normal live stream continues. The server preserves this field and does not
reinterpret, reorder, filter, or modify the observation based on its value.

The field remains optional for backward compatibility with payloads and
database records created before this firmware field existed. When absent, the
server accepts the payload as `UNSPECIFIED` for logging purposes.

The MQTT receiver creates `TelemetryMessage` from the decoded JSON, so required sections and field types are validated at ingestion. The model allows additional fields inside the payload to support compatible firmware extensions, but it does not replace missing values or apply scientific corrections. `node_id` is derived from `payload.node.id`.

## Local server startup

`src/enose_server/main.py` exposes `run()` and supports direct startup with:

```bash
PYTHONPATH=src ./.venv/bin/python -m enose_server.main
```

The application also supports direct execution with the repository interpreter:

```bash
./.venv/bin/python src/enose_server/main.py
```

The application uses the configured `API_HOST` and `API_PORT`, starts MQTT according to `MQTT_ENABLED`, and serves the frontend from a path relative to the Python module rather than the current working directory. The current local configuration enables MQTT, uses TLS, subscribes to `enose/node-001/telemetry`, and enables `MQTT_DEBUG` for terminal diagnostics. Credentials must be supplied through environment configuration for deployments; they must not be committed.

The repository can run in-memory or PostgreSQL depending on `DATABASE_ENABLED`.

## MQTT diagnostics and ingestion

`src/enose_server/hivemq_api/client.py` logs the complete operational path without logging the MQTT password:

```text
startup configuration
connect() result
Paho network activity
broker CONNACK
subscription request and SUBACK
received MQTT sequence, boot, node, and delivery type
database sequence and persistence result
JSON/Pydantic validation errors
telemetry processing failures
disconnect reason
```

The MQTT client forwards validated messages to the asynchronous ingestion handler. `on_log` is controlled by `MQTT_DEBUG`; the default local value is `true` so connection problems are visible in the terminal.

Each received publication emits an INFO log in the following form, so live and
bulk backlog traffic can be distinguished directly in the console:

```text
[MQTT_RX] seq=14 boot=20 node=node-001 delivery=BACKLOG
```

The log is emitted once per MQTT publication and does not log the complete
payload or credentials. A payload without `delivery` is logged with
`delivery=UNSPECIFIED`.

After the PostgreSQL transaction completes successfully, the repository emits
the persistence result for the canonical measurement:

```text
[DB] seq=14 result=INSERTED
```

`INSERTED` means that the observation identity created a new row in
`measurements`. A repeated identity is reported as `DUPLICATED`; the
`message_instances` audit row and duplicate event behavior remain unchanged.
No `[DB]` success line is emitted when the transaction fails.

## Frontend real-time display

The local frontend connects to `/api/ws` and displays telemetry for expected
nodes (`node-001` through `node-005`). Node identity comparison is
case-insensitive because the firmware payload uses `node-001` while the
human-facing label may use `Node-001` or `NODE_01`.

The card list is always visible even when nodes are offline so operators can
open historical views without waiting for a live publication.

The nodes area includes a direct `Ver histórico` action linked to the currently
selected node so operators can jump to per-node historical analysis without
opening the lower detail section first.

Current live-state rule in `index.html`:

- node card appears online only when MQTT/WiFi are true **and** telemetry is
  a recent `LIVE` publication according to `received_at` and the configured
  sampling-period staleness logic;
- stale or missing live telemetry is shown as not transmitting;
- a received `BACKLOG` publication is shown as `RECUPERANDO BACKLOG` so the
  operator can see recovery activity before live telemetry resumes;
- `BACKLOG` publications never update the real-time chart series. Only
  `LIVE` publications may add real-time points;
- bootstrapped `/api/nodes` data is used for node identity/context, not to
  fake active live trends.

## Historical node query view

`src/enose_server/frontend/node-history.html` implements a dedicated per-node
historical analysis page.

Behavior:

- frontend never connects directly to PostgreSQL;
- historical queries go through FastAPI endpoints;
- payload is not downloaded in bulk by default;
- full payload is requested only when the user explicitly asks for it (chart
  point click or date-targeted payload query);
- the historical page also maintains a live node-state panel (WebSocket + API
  bootstrap) using the same transmission/staleness logic as `index.html`.

Historical controls:

- date windows: `1d`, `3d`, `7d`, `15d`, `30d`, `max`;
- payload query module by explicit date/time input (`datetime-local`), resolved
  by nearest `device_timestamp` in backend;
- per-chart quick controls: extend horizontal, zoom in, zoom out, reset to
  original window.

Live-status panel in `node-history.html` currently displays:

- node connectivity state and live badge (`EN VIVO` / `SIN TRANSMISION`);
- top monitoring tiles: BME280 temperature, BME280 humidity, BMP280 pressure,
  WiFi RSSI, and sample sequence/rate;
- WiFi/MQTT connectivity fields (SSID, BSSID, channel, RSSI, IP, MAC,
  WiFi reconnects, MQTT reconnects).

Historical charts currently include:

- MQ resistance;
- DS18B20 temperatures;
- environmental temperature;
- humidity;
- environmental pressure;
- MQ voltages + ADS1115 reference voltage.

Each chart keeps hover tooltip behavior for exact value/time readout and allows
explicit payload retrieval by clicking the chart region. The hover timestamp
in `node-history.html` displays the complete measurement date and time in
`DD/MM/YYYY HH:MM:SS` format, not only the time of day.

### Longitudinal chart visualization limit

The historical charts preserve and query the observations in the selected
server-side time range; the visualization must not be interpreted as a
replacement for the stored measurements. The renderer uses a single SVG path
for the point marks of each series, with a minimal colored stroke and no dark
per-point border. This avoids the previous black-line artifact caused by
overlapping outlined circles while retaining the complete point sequence for
hover and explicit payload queries.

There is a real display limit even when the database and API can provide more
observations: a finite screen width cannot show every sample as a visually
separate mark when many samples share the same pixel. A provisional operational
threshold of approximately `500,000` points per selected period should be used
for future performance testing and visualization safeguards. This is a
frontend visualization limit only; it must not be used to delete, overwrite,
decimate, or otherwise discard the preserved observations. Detailed inspection
of dense periods must use the chart's temporal zoom and explicit payload query
tools. Any future hard cap or server-assisted loading strategy must be
documented and implemented separately from raw-data persistence.

The `Recargar datos` control re-queries the complete historical result for the
selected node and range, including newly persisted observations. For relative
ranges (`1d`, `3d`, `7d`, `15d`, and `30d`), the frontend captures the range
start when the range is selected and sends it as the optional `since` query
parameter on subsequent page requests. This keeps the chart start fixed while
the current endpoint extends as new telemetry arrives. The `max` range does
not send `since` and continues to include all available history. Changing the
range recalculates its start and clears the chart zoom; reloading data keeps
the current chart zoom state.

The FastAPI historical endpoint accepts `since` in addition to
`range_window`. When provided, `since` takes precedence over the relative
window calculation for both row retrieval and total-count calculation. The
endpoint remains backward-compatible for clients that only send
`range_window`.

## Sensor status indicator

The node cards in `src/enose_server/frontend/index.html` include a compact sensor-status strip. It is derived exclusively from fields already present in the telemetry payload and does not modify the JSON contract or backend.

The strip displays indicators for:

```text
MQ31
MQ32
MQ135
DS18B20 ×3, linked through linked_mq
BME280
BMP280
ADS1115, using channels A0 through A3
```

Each indicator uses a component-specific color ring and a status-colored center:

```text
green  = OK and recent
yellow = warning because the observation is stale
red    = invalid reading
gray   = missing data
```

Status logic is intentionally conservative:

- MQ readings must be present in `mq[]`; their existing numeric reading is used only to infer validity when the firmware does not provide `valid`.
- DS18B20 readings must be present in `environment.ds18b20[]` for `MQ31`, `MQ32`, and `MQ135` through `linked_mq`.
- BME280 and BMP280 use their existing `valid` fields.
- ADS1115 requires `adc.channels[]` entries with `channel_name` values `A0`, `A1`, `A2`, and `A3`; the `channel_name` field is the authoritative lookup because it is the field used by the ESP32 payload.
- Recency is calculated from the existing device timestamp and `sampling.sample_period_ms`; no arbitrary temperature, pressure, humidity, voltage, or resistance threshold is used.

The native tooltip reports the short component name and status, for example `BME280 — OK`, `MQ135 — Lectura inválida`, or `BMP280 — Sin datos`. A node-level status is calculated internally from the worst sensor status without adding fields to the JSON.

The indicator CSS remains intentionally small: it is rendered as a row of dots inside the existing node card rather than as a new panel or card. The desktop node-card grid has five active content columns so the sensor strip and last-sample value remain aligned with the node identity, connectivity state, and navigation arrow.

## Recent protocol and monitoring improvements

The current implementation includes these verified improvements:

- `time.timestamp_utc` accepts an explicit empty string only for the known
  missing-device-time case. Other invalid timestamp values remain rejected.
- A missing device timestamp is stored as `NULL` in the structured
  `device_timestamp` columns while the complete JSONB payload is preserved
  unchanged.
- `measurements` and `message_instances` require nullable
  `device_timestamp` columns for all future schema creation and setup.
- Historical queries exclude rows with `device_timestamp IS NULL`, so
  backlog observations without NTP cannot enter time-based charts.
- `BACKLOG` reception is displayed as `RECUPERANDO BACKLOG` and never adds
  points to real-time chart series.
- Only recent `LIVE` publications count as an active live device. The main
  dashboard reevaluates `received_at` every second, so it transitions from
  `LIVE` to `SIN TRANSMISION` without a page reload when publications stop.
- A subsequent `LIVE` publication clears the backlog-recovery state. The
  implementation follows the strict protocol assumption that backlog is
  drained before live sampling resumes; simultaneous `LIVE` plus `BACKLOG`
  handling is not implemented.
- Tests cover empty-timestamp backlog acceptance and exclusion from the local
  historical repository. The six-test count is historical; current validation
  is recorded in Section 51.

## Pending work and known unresolved issues

The following items remain unresolved and must not be interpreted as solved by
the server changes above:

- Reset-reason reporting is repaired. Recent payloads correctly report
  `node.reset_reason: "power_on"`; broader reset-cause verification remains a
  future firmware test activity, not a current known failure.
- Device-health reporting, including the final semantics and reliable value of
  `device_health.mqtt_connected`, remains unimplemented. The backend preserves
  the field and uses server reception plus delivery type for monitoring.
- `BACKLOG` observations sent without Wi-Fi may contain an empty NTP timestamp
  because NTP cannot synchronize without Wi-Fi. The server preserves them with
  structured `NULL`, does not reconstruct their time, and does not alter the
  firmware payload.
- The current implementation assumes a short Wi-Fi outage does not interrupt
  node power when a future analysis considers `uptime_ms`, `unix_epoch_s`, and
  `last_sync_epoch_s`. This is an analysis assumption, not a server guarantee.
- Existing PostgreSQL databases are aligned automatically by the versioned
  startup migration described in Section 51. Manual `ALTER TABLE` remains a
  fallback only for older application versions.
- PostgreSQL persistence hardening is implemented as described in Section 51.
  Backup/restore automation is implemented outside FastAPI; restore drills,
  retention policy, and deployment automation remain operational gates.
- The API contract, WebSocket message contract, frontend-visible telemetry
  subset, node state machine, silence policy, authentication, and event
  taxonomy remain open architectural decisions.
- The frontend has no automated browser test for the full sequence
  `LIVE -> SIN TRANSMISION` or for the `BACKLOG -> LIVE` transition. Current
  validation uses JavaScript syntax checks, backend tests, and manual/live
  telemetry verification.
- MQTT credentials and broker settings have no sensitive defaults in
  `src/enose_server/config.py`. MQTT is disabled unless explicitly enabled,
  and production operation must provide `MQTT_HOST`, `MQTT_USERNAME`, and
  `MQTT_PASSWORD` through environment configuration. Real secrets must not be
  committed.

## Current verification

The implemented baseline is covered by the current tests for:

- health endpoint availability;
- ESP32 payload validation and node identity;
- rejection of missing required payload sections;
- acceptance and preservation of backlog payloads with an empty timestamp;
- exclusion of missing-timestamp observations from local history queries.

The frontend has also been verified with live HiveMQ telemetry: all seven sensor indicators rendered in the node card, the ADS1115 tooltip reported all four channels as `OK`, and the WebSocket delivered updates without changing the telemetry payload.

The server has been verified locally with MQTT enabled: HiveMQ returned `CONNACK`, the subscription received `SUBACK`, telemetry publications were received, and `GET /api/nodes` returned the `node-001` payload. The health endpoint and the current test suite also pass.

The items listed as open architectural decisions remain open; this section
documents implementation status, not permanent production decisions.

## Frontend additions: privacy and visual theme

The current implementation includes the following additional frontend
behavior in both:

```text
src/enose_server/frontend/index.html
src/enose_server/frontend/node-history.html
```

### Project footer

Both frontend pages display a project footer that documents:

- E-NOSE Phase II as an experimental metrological data-acquisition system;
- the `Preserve first, process later` principle and the need to preserve
  original observations for reproducible analysis;
- the privacy requirement to share payloads, node identifiers, and project
  data only with authorization;
- the prohibition on publishing credentials;
- author: Juan David Vega.

The footer is responsive and must not obscure or replace telemetry controls.

### Dark-mode control

Both frontend pages include an accessible header button for light/dark mode.
The implementation:

- stores the preference under the shared `localStorage` key `enose-theme`;
- restores the same preference when navigating between the monitor and the
  node-history page;
- uses the operating-system dark preference only when no saved preference
  exists;
- updates `aria-pressed`, the button label, icon, tooltip, and the HTML
  `theme-color` metadata;
- switches the established CSS tokens (`paper`, `ink`, `line`, `navy`,
  `teal`, and semantic status colors) rather than changing telemetry data or
  chart-series logic;
- preserves the existing semantic colors for `ok`, `warn`, `error`, and
  `none`, as well as the MQTT, Wi-Fi, LIVE, BACKLOG, and WebSocket behavior.

The dark theme must not hide chart axes, legends, tooltips, status indicators,
payload output, controls, or footer content. New frontend components must use
the existing CSS tokens so both themes remain readable and responsive.

This visual addition does not change the telemetry JSON contract, persistence,
historical API, WebSocket message format, or scientific processing rules.

The current validation for this addition includes JavaScript syntax checks for
both pages, browser verification of light/dark switching and persistence,
responsive footer checks, and the existing backend test suite. The suite
had six tests at the time of this historical visual update; the current suite
and PostgreSQL integration evidence are recorded in Section 51. The
Starlette/httpx deprecation warning remains an environment dependency warning.

# 41. Core Rule

When in doubt, preserve the observation and make the uncertainty/event explicit.

The server exists primarily to ensure:

**receive → preserve → validate → store → expose → monitor**

not to silently "fix" the experiment.

# 42. Frontend Map and Web Weather Change History

This section records the frontend work implemented during the map and weather
layout session. It is a change history and maintenance reference. It does not
replace the telemetry contract or authorize scientific processing.

## 42.1 Functional Colombia map

`src/enose_server/frontend/index.html` contains a functional Colombia map in
the header, above the `Nodos activos` section. The map is a separate layout
block and does not intercept normal page interaction:

- the SVG itself uses `pointer-events: none`;
- only `.map-node` groups use `pointer-events: auto`;
- map node clicks call the existing `selectNode()` action;
- row selection and map selection therefore share `selectedNodeId` and the
  same detail/history rendering path;
- the selected map node receives the same visual synchronization as the active
  table row.

The contour is not hand-drawn. It is stored in
`src/enose_server/frontend/colombia.geojson`, derived from the public Natural
Earth country geometry, filtered to Colombia and simplified with mapshaper.
The frontend projects this GeoJSON geometry into the SVG path at runtime.
`preserveAspectRatio="xMidYMid meet"` and a uniform map scale preserve the
geographic aspect ratio.

The map currently displays five approximate city references:

- Bogota: `4.711, -74.0721`;
- Bucaramanga: `7.1254, -73.1198`;
- Riohacha: `11.5444, -72.9072`;
- Barrancabermeja: `7.0653, -73.8547`;
- Chita, Boyaca: `6.1883, -72.4742`.

These are orientation points for the monitoring interface, not survey-grade
locations, node measurements, or metrological claims. City names and
coordinates are maintained in the frontend `CITY_CATALOG`; node assignments
are maintained independently through `FRONTEND_NODE_LOCATIONS`.

All five nodes currently resolve to Bucaramanga. Nodes sharing a city are
distributed around the city point with a fixed radial offset. Node orb colors
reuse the existing table status semantics: live, no transmission, or no data.
The node number is derived from the existing node alias/id and no new node
identity field is introduced.

## 42.2 Configurable node locations

`src/enose_server/config.py` defines the default locations and
`FRONTEND_NODE_LOCATIONS` may override them from `.env`. The backend exposes
these values through the isolated `GET /api/frontend-config` endpoint.
The frontend merges that response with safe defaults and never writes the
locations to PostgreSQL.

To move a node later, edit only its object in `FRONTEND_NODE_LOCATIONS`:

```dotenv
FRONTEND_NODE_LOCATIONS={"NODE_01":{"city":"Bogota","lat":4.711,"lon":-74.0721}}
```

Use the canonical city catalog name when possible. The location is a display
and weather-query setting; it must not be used to rewrite historical node
observations or their original payloads.

## 42.3 Map layout history and final dimensions

The map layout was iteratively corrected for desktop aspect ratio, duplicated
grids, excess whitespace, and overlapping labels. The final active layout is:

- `.map-stage`: `width: min(100%, 689px)`;
- `.map-stage`: `height: clamp(238px, 32.1vw, 490px)`;
- existing top/bottom section margins remain `6px auto -30px`;
- mobile map canvas height: `238px`;
- desktop layout: map canvas plus the weather panel at the right;
- mobile layout: map canvas followed by the weather panel;
- the original `.mesh-field` header grid remains the only header grid;
- the former SVG grid overlay was removed;
- the map layer uses a final `scale(.9025)` reduction without changing the
  geographic projection.

City labels use the same sans-serif family as the header subtitle, but at a
reduced `7.65px` size. All labels open to the right of their city point except
Barrancabermeja, which uses `text-anchor: end` and opens to the left. Bogotá
and Chita have separate vertical offsets, and Chita has an additional
rightward offset, to keep their labels near their geographic points without
intersection. Do not solve future overlaps by changing city coordinates:
adjust the label offsets or layout direction instead.

## 42.4 Independent web weather panel

The right-hand panel in `index.html` is a display of external city weather,
not telemetry belonging to a node. It is deliberately separate from the
MQTT/WebSocket pipeline and from the node detail values.

The backend endpoint is:

```text
GET /api/city-weather/{node_id}
```

`src/enose_server/api/routes.py` resolves the selected node to its configured
city, then queries Open-Meteo using the city latitude/longitude. The query is
performed in `asyncio.to_thread()` so the synchronous standard-library HTTP
request does not block the FastAPI event loop. No MQTT payload or database row
is changed.

The weather service behavior is intentionally conservative:

- successful results are cached for 10 minutes;
- failed results are cached for 60 seconds to avoid repeated outage traffic;
- the upstream request has a four-second timeout;
- malformed, incomplete, unavailable, or failed upstream data returns HTTP
  200 with `available: false`;
- the frontend displays `Sin datos telemétricos web` and keeps the rest of the
  monitor functional;
- the panel shows temperature, relative humidity, pressure, wind speed and
  wind direction, plus the provider condition label and observation time;
- displayed web values are explicitly labeled as independent from the node.

The endpoint and cache must not be used as evidence of sensor validity,
device connectivity, or measurement quality. A future weather provider may be
substituted behind the same endpoint contract without changing telemetry
processing.

## 42.5 Frontend validation performed

The final session state was checked with:

- inline JavaScript extraction and `node --check`;
- Python compilation of `routes.py`, `main.py`, and `config.py`;
- the backend test suite, currently eight passing tests;
- deterministic weather success and failure tests using a mocked provider;
- browser verification at `1920x1080`;
- browser verification at `390x844`;
- five city labels and five node markers present;
- no bounding-box intersection between city labels;
- Barrancabermeja left anchor and all other city labels right anchored;
- no horizontal overflow on mobile;
- selection synchronization between table row, map orb, node detail and
  independent weather request.

The known test output includes a Starlette/httpx deprecation warning from the
test environment. It is not a telemetry or map failure.

## 42.6 Reversion checkpoint

Before the first map implementation edit, a file checkpoint was created at:

```text
.checkpoints/2026-08-17-colombia-map-before/
```

It contains the pre-map copies of the frontend, configuration, routes and
`.env.example`. The repository had no prior Git commits at that time, so no
checkpoint commit was created and existing untracked files were not bundled
into a new commit.

# 43. Null Sensor Readings and Hardware-Failure Tolerance

This section records the implementation added on 2026-08-17. It extends the
previous BME280/BMP280 null-value fix to every current sensor family. It is a
temporary implementation record for the existing telemetry contract; it does
not finalize the future event taxonomy or node state machine.

## 43.1 Problem and previous behavior

The Pydantic telemetry models originally declared sensor measurements as
non-null `float` or `int` values. When a disconnected or failed sensor sent
`null`, validation failed in the MQTT receiver before the message reached the
ingestion handler, repository, node projection, or WebSocket broadcast.

The first correction allowed missing BME280/BMP280 temperature, pressure, and
humidity values. The current correction extends the same preservation rule to
MQ sensors, DS18B20, ADS1115 channels, and raw environmental sensor readings.

## 43.2 Implemented model changes

The typed models in `src/enose_server/models/telemetry.py` now accept `None`
for measurement values in the following fields:

### BME280 and BMP280

- `temperature_c`;
- `pressure_pa`;
- BME280 `humidity_percent`;
- raw ADC values `temperature_adc`, `pressure_adc`, and `humidity_adc`.

### MQ sensors

All current MQ variants, including MQ-3, MQ-135, and future MQ-X names, accept
null values for:

- `rl_ohms`;
- `vout_v`;
- `vref_v`;
- `rs_ohms`.

The sensor name, type, and channel remain required because they identify the
observation source and are not measurement values.

### DS18B20

`temperature_c` accepts `null`. The link to the MQ sensor, GPIO, ROM, and
`valid` flag remain part of the sensor identity/status metadata.

### ADS1115

The following channel measurements and conversion values accept `null`:

- `full_scale_range_v`;
- `lsb_v`;
- `data_rate_sps`;
- `raw`;
- `voltage_v`.

Channel identity and descriptive metadata remain required: `channel`,
`channel_name`, `sensor_name`, `sensor_type`, `gain`, and
`conversion_mode`. An empty `channels` list remains valid when no channels
are reported.

The `valid` fields are preserved as received and are not inferred or rewritten
by the backend.

## 43.3 Runtime behavior

When a telemetry message contains the required payload structures and null
sensor measurements:

1. Pydantic validation succeeds.
2. The original null values remain null in `model_dump(mode="json")`.
3. The repository stores the complete payload without substituting zero,
   server time, or another value.
4. The current node projection is updated normally.
5. The WebSocket broadcast occurs after successful persistence.
6. The node is not marked disconnected solely because a sensor value is null.

PostgreSQL JSONB remains the authoritative preservation layer. Null sensor
values are therefore retained in `measurements`, `message_instances`, and the
current `nodes.last_payload` when PostgreSQL persistence is enabled. The
structured `device_timestamp` rules are unchanged.

The frontend already treats non-finite values as unavailable for display and
charting. It shows a placeholder instead of inventing a numeric value, and it
does not use sensor numeric values as the node connectivity criterion. A
sensor may therefore report no value while the node continues transmitting.

## 43.4 Metrological and engineering justification

The server must preserve the distinction between:

- a missing sensor observation (`null`);
- a valid numeric observation, including zero where physically meaningful;
- a transport or node communication failure;
- a later server-derived diagnostic.

Converting `null` to zero would create a false primary observation. Rejecting
the complete message would discard valid acquisition context, node state,
sequence information, and the evidence that the sensor failed. Accepting and
preserving the null value is therefore the conservative behavior required by
the project principle `Preserve first, process later`.

## 43.5 Hardware power-rail failure boundary

This implementation handles the case in which the ESP32 remains alive and
publishes a structurally valid payload whose sensor values are null. If a
3.3 V failure also resets or powers off the ESP32, no telemetry publication
will arrive. The server can then detect node silence, but it cannot prove that
the cause was the 3.3 V rail rather than Wi-Fi, MQTT, power, firmware, or
another communication failure.

Sensor objects and required metadata remain part of the current contract.
The implementation does not yet accept an entirely missing sensor object or a
`null` calibration object. Such a change requires a real firmware payload
example before widening the protocol contract.

No sensor or power-rail events are created by this change. Future event logic
may distinguish an individual sensor failure from a simultaneous failure of
all sensors and ADS1115, but any power-rail diagnosis must be recorded as a
suspected cause rather than an unverified fact.

## 43.6 Verification

`tests/test_api.py` includes a preservation test with BME280, BMP280, MQ, DS18B20,
and ADS1115 values set to `null`. The test verifies that the message validates,
the node projection updates, and the null values remain available afterward.

The complete test suite passes with nine tests. The known Starlette/httpx
deprecation warning remains an environment dependency warning and is not
caused by null sensor handling.

# 44. Cumulative Update — Sensor and Node Realtime Events

Date of implementation update: **2026-08-17**.

This section is additive. Previous sections remain part of the project
history. In particular, Section 43.5 accurately described the state of the
implementation when it was written. Its statement that no sensor events were
created is superseded by this section; the hardware power-rail limitation and
the rule that a `null` value is not proof of node disconnection remain valid.

## 44.1 Scope and preservation rules

This update adds operational events for sensor transitions and node delivery
state. It does not change:

- the ESP32 JSON contract;
- the meaning or storage of `null` sensor readings;
- the `measurements` or `message_instances` persistence path;
- duplicate detection;
- sequence-gap detection;
- out-of-order classification;
- MQTT QoS, acknowledgement, or reconnect behavior;
- scientific processing or chart representation of missing values.

The event system complements the primary observation:

```text
measurement value = null
        +
SENSOR_DISCONNECTED transition event
```

These remain separate facts. A sensor event does not rewrite, remove,
interpolate, or replace the measurement.

## 44.2 New and updated functions

The following inventory records the implementation surface and the reason for
each change. Existing functions were extended in place; no duplicate event
service or event table was introduced.

### `src/enose_server/sensor_events.py`

New module containing pure event-classification helpers:

- `SENSOR_EVENT_TYPES`, `NODE_EVENT_TYPES`, and `REALTIME_EVENT_TYPES` define
  the event types allowed to reach the realtime notification channel.
- `sensor_states(payload)` identifies the current state of each physical
  component independently by node payload. A component is disconnected when
  it has no finite primary measurement; `valid` metadata is preserved and is
  not rewritten.
- `sensor_transition_events(previous_payload, current_payload)` emits only
  `SENSOR_DISCONNECTED` for connected-to-disconnected transitions and
  `SENSOR_CONNECTED` for disconnected-to-connected transitions.
- `sensor_status_summary(payload)` produces the sensor status context used by
  node notifications.
- `node_state(payload)` classifies a payload as `BACKLOG`, `LIVE`, or
  `DISCONNECTED`. `BACKLOG` is determined by `delivery.type`; an explicit
  `LIVE` delivery, or a legacy payload without delivery that reports healthy
  Wi-Fi/MQTT, is classified as `LIVE`; a live publication with failed reported
  connectivity is classified as `DISCONNECTED`.
- `node_event_details(...)` centralizes node alias, state, delivery type,
  server time, device time, boot, sequence, and sensor status context.

### `src/enose_server/repository/postgres.py`

Updated `PostgresTelemetryRepository.save()` to:

- read the previous node state from the existing `events.details` history or,
  for legacy rows, infer the initial state from `nodes.last_payload`;
- persist one `NODE_BACKLOG`, `NODE_LIVE`, or `NODE_DISCONNECTED` event only
  when the node state changes;
- retain all existing duplicate, gap, and out-of-order event branches;
- return the event records, including the existing PostgreSQL `events.id`,
  only after the transaction succeeds.

New `PostgresTelemetryRepository.mark_silent(now, timeout_seconds)`:

- checks `nodes.last_seen_at` against the configured server-side threshold;
- creates one `NODE_DISCONNECTED` event with reason `silence_timeout`;
- remains idempotent because the latest node event state is checked before
  insertion;
- records both the event time and `last_message_received_at`.

Updated `_record_event()` to return the existing database event identifier and
to accept an explicit `occurred_at`. Existing internal event types continue
to use the same table and JSONB `details` field.

### `src/enose_server/repository/memory.py`

Updated `InMemoryTelemetryRepository.save()` to mirror node and sensor
transition behavior for local development and tests. New helpers/state are:

- `_node_states` for per-node current state;
- `mark_silent()` for deterministic local silence testing;
- `_persist_event()` for local event identifiers and event history.

The in-memory repository is a test/local implementation. PostgreSQL remains
the authoritative production event store.

### `src/enose_server/repository/protocol.py`

Updated the repository contract so `save()` returns persisted event records and
added `mark_silent(now, timeout_seconds)` for the common node-silence monitor.

### `src/enose_server/main.py`

Updated `process_telemetry()` to broadcast the persisted telemetry payload as
before and then broadcast only approved realtime events.

New functions:

- `broadcast_events(events)` filters event types before WebSocket delivery;
- `monitor_node_silence()` periodically asks the repository to persist node
  silence transitions and broadcasts the resulting events.

The FastAPI lifespan now starts and cancels the silence monitor cleanly with
the application. Cancellation occurs before repository shutdown.

### `src/enose_server/config.py` and `.env.example`

Added `NODE_SILENCE_TIMEOUT_SECONDS`, defaulting to `15.0` seconds. This
matches the existing frontend staleness window for the nominal 5-second,
0.2-Hz sampling period while remaining operationally configurable.

## 44.3 Current event taxonomy and transition semantics

### Sensor events

The existing sensor event types remain:

```text
SENSOR_DISCONNECTED
SENSOR_CONNECTED
```

State is independent for every `node_id + sensor_id`. Repeated `null` values
do not create repeated events. A reconnect event is created only when the
first finite measurement follows a disconnected state.

### Node events

The current node notification types are:

```text
NODE_BACKLOG
NODE_LIVE
NODE_DISCONNECTED
```

The transition rules are:

```text
unknown/disconnected/live -> BACKLOG       => NODE_BACKLOG
unknown/backlog/disconnected -> LIVE       => NODE_LIVE
live/backlog -> DISCONNECTED                => NODE_DISCONNECTED
same state -> same state                     => no new event
```

The first observed `LIVE` or `BACKLOG` state can therefore create one
initialization event. This is intentional: it provides an operational record
of the first connection or recovery observed by the server. A normal stream
of repeated `LIVE` or `BACKLOG` publications does not create repeated popups.

`NODE_LIVE` includes `disconnected_sensors`, `sensor_status`, node identity,
boot, sequence, device timestamp, and server timestamp. This allows an
operator to distinguish a newly live node with a sensor fault from a fully
connected node.

`NODE_DISCONNECTED` can be caused by an explicit live payload reporting failed
Wi-Fi/MQTT state or by the server silence monitor. Silence is a transport and
availability diagnosis; it does not prove a power-rail, firmware, Wi-Fi, or
MQTT root cause.

## 44.4 Existing PostgreSQL event infrastructure

No new table or schema was added. All event types use the existing table:

```text
events(
    id,
    node_id,
    event_type,
    occurred_at,
    details JSONB
)
```

Event context is stored in `details`, including `node_alias`, `node_state`,
`previous_state`, `delivery_type`, `server_received_at`,
`device_timestamp`, `boot_counter`, `sample_sequence`, and sensor status.

The existing event identifier is the source of frontend idempotency. The
frontend does not invent a second event identity. Existing event rows created
before this update remain valid; their absence of node-state details means
the first subsequent observation initializes the new state model.

## 44.5 Realtime WebSocket and frontend notification decisions

Telemetry messages retain their existing WebSocket shape. Event notifications
use a separate envelope:

```json
{
  "type": "event",
  "event": {
    "id": 123,
    "node_id": "node-001",
    "event_type": "NODE_LIVE",
    "occurred_at": "2026-08-17T14:03:40+00:00",
    "details": {}
  }
}
```

Only `SENSOR_*` and `NODE_*` notification types pass through
`broadcast_events()`. `DUPLICATE_MESSAGE`, `SAMPLE_SEQUENCE_GAP`,
`OUT_OF_ORDER_MESSAGE`, MQTT diagnostics, and other internal events remain
available to the backend/database but do not create frontend popups.

Both `index.html` and `node-history.html` now:

- deduplicate notifications using the existing event `id`;
- display node, sensor, server timestamp, and sensor-fault context;
- show a `NODE_LIVE` notification with either all sensors connected or the
  list of disconnected sensors;
- allow manual dismissal through a close control;
- automatically dismiss notifications after 15 seconds;
- animate insertion, oldest replacement, stack reflow, and dismissal with a
  reduced-motion fallback;
- keep at most five active notifications, removing the oldest visible one
  when a sixth arrives.

The frontend remains a renderer. It does not infer a database event from a
`null` value or from a local timer. Node silence decisions originate in the
backend monitor and are persisted before being broadcast.

## 44.6 Operational decisions

The following temporary operational decisions are now active:

1. The existing `events` table and JSONB `details` are sufficient; no schema
   migration is required for this event layer.
2. `NODE_SILENCE_TIMEOUT_SECONDS=15` is the local default. Deployments may
   change it through environment configuration after considering the node
   sampling period and network behavior.
3. Node state is per node, while sensor state remains per node and sensor.
4. A sensor `null` does not make the node disconnected.
5. A backlog event identifies transport recovery activity, not a measurement
   quality failure.
6. A live event identifies server-observed node availability, not chemical
   measurement validity. Sensor status is reported separately.
7. A popup is transient presentation only. PostgreSQL remains the source of
   truth for event history.
8. The dedicated historical events page is intentionally not implemented in
   this update. Event history remains available in PostgreSQL for the later
   frontend task.

## 44.7 Verification and known limits

The current test suite contains 15 passing tests covering:

- transition-based sensor disconnect/reconnect behavior;
- independent sensor and node state;
- one backlog event for repeated backlog publications;
- backlog-to-live transition;
- live notification sensor context;
- live-to-disconnected health transition;
- silence transition idempotency;
- realtime filtering of non-notification event types;
- existing payload validation, null preservation, history, and weather tests.

Inline JavaScript in both active frontend pages passes `node --check`.

The Starlette/httpx deprecation warning remains an environment dependency
warning. A live PostgreSQL integration test was not run in the local test
session; the PostgreSQL SQL path was inspected and the local repository tests
exercise the same transition contract. A deployment should verify the
transaction against the configured PostgreSQL instance before a longitudinal
campaign.

## 44.8 Visual notification animation update

Date of visual update: **2026-08-17**.

The notification behavior in `index.html` and `node-history.html` was refined
without changing event identity, event filtering, persistence, or the five
notification limit.

New frontend helpers:

- `captureToastPositions()` records the current vertical positions of active
  notifications before insertion or removal.
- `animateToastReflow(previousPositions)` uses the Web Animations API and a
  spring-like easing curve to move remaining notifications smoothly when the
  stack changes.
- `dismissEventToast(toast)` now removes a notification after its exit
  animation instead of removing it synchronously.

Updated `showRealtimeEvent(event)` behavior:

- new notifications are inserted at the top of the stack;
- when a sixth notification arrives, the oldest notification leaves from the
  bottom while the new notification enters from the right with opacity, scale,
  and blur changes inspired by macOS system notifications;
- remaining notifications animate into their new positions;
- manual close and automatic timeout use the same animated exit path;
- `prefers-reduced-motion: reduce` disables transform and blur animation while
  preserving the notification state and controls.

This remains presentation only. PostgreSQL/event identifiers remain the
source of truth, and the frontend continues to deduplicate by the existing
event `id`.

## 44.9 Firmware limitation — ESP32 I2C lock after 3.3 V failure

Known firmware/hardware issue reported during a 3.3 V power-rail failure:

```text
421982][E][Wire.cpp:513] requestFrom(): i2cRead returned Error 263
```

Observed effect: the ESP32 can stop completing the measurement cycle after
the I2C read error. The backend then receives no further telemetry and may
persist a single `NODE_DISCONNECTED` event through the existing silence
monitor. This backend event means only that telemetry stopped; it does not
identify the 3.3 V rail, I2C bus, sensor hardware, or firmware as the proven
root cause.

This issue is explicitly deferred to the firmware/other-system work. The
server must not add I2C recovery, sensor reset, measurement fabrication, or
automatic power-rail diagnosis. The original telemetry-preservation and
node-silence behavior remain unchanged until a documented firmware fix is
available.

The frontend event popup may therefore show `NODE_DISCONNECTED` after the
configured silence timeout. That notification is an availability diagnostic,
not a scientific measurement-quality conclusion.

# 45. Cumulative Update — Sensor Diagnostics, Realtime Notifications, and LAN Access

Date of documentation update: **2026-08-18**.

This section records the current operational state and the findings from the
recent sensor-event and frontend-notification work. It is additive: previous
sections are historical records and are not deleted. Where an earlier section
describes an intermediate state, this section identifies the current behavior
without rewriting that history.

## 45.1 Current implementation surface

The current implementation has these responsibilities and boundaries:

```text
ESP32 firmware
    acquires sensors and ADC values
    preserves acquisition context in telemetry JSON
    publishes telemetry through MQTT

MQTT receiver / FastAPI backend
    receives and validates the payload
    preserves the complete payload
    stores measurements and message instances
    classifies sensor and node state transitions
    persists operational events in PostgreSQL
    broadcasts persisted realtime events through WebSocket

Frontend
    renders telemetry and null values as missing data
    renders backend event envelopes as notifications
    deduplicates notifications by events.id
    does not infer sensor events from null values locally

Firmware and hardware work outside this repository
    recovers the I2C bus after the 3.3 V failure
    restores ADS1115 and environmental-sensor acquisition
    determines the physical root cause of the I2C lock
```

The backend is not responsible for resetting sensors, recovering the I2C bus,
fabricating measurements, interpolating nulls, or proving that a transport
failure was caused by a particular power rail or component.

## 45.2 Null preservation and sensor identity

The server accepts and preserves null measurement values for the current MQ,
DS18B20, BME280, BMP280, and ADS1115 fields documented in Section 43. The
complete JSON payload remains available in the existing persistence path.

The following physical identities are independent in event classification:

```text
environment.bme280       -> BME280
environment.bmp280       -> BMP280
adc.channels[A0]         -> ADS1115:A0
adc.channels[A1]         -> ADS1115:A1
adc.channels[A2]         -> ADS1115:A2
adc.channels[A3]         -> ADS1115:A3
```

The backend does not make BMP280 or ADS1115 depend on BME280. If several
components generate events at the same server time, the received payload
indicated that several components were unavailable in that observation; it is
not evidence that the backend caused one component to disconnect another.

For event-state classification:

- a component with no finite primary measurement is `DISCONNECTED`;
- an explicit `valid: false` is authoritative and classifies the component as
  `DISCONNECTED`, even if a numeric field is also present;
- a finite measurement with no explicit invalid flag is `CONNECTED`;
- repeated null/invalid observations do not create repeated events;
- the same sensor name or ADC channel is tracked independently for each node.

The payload structure is still required. A missing sensor object or missing
ADC channel cannot be interpreted as a confirmed reconnection by the backend
without a protocol decision defining absence semantics.

## 45.3 Realtime event behavior

The existing PostgreSQL `events` table remains the event source of truth. No
new event table or parallel event service was introduced.

Sensor transition events are:

```text
SENSOR_DISCONNECTED
SENSOR_CONNECTED
```

Node transition events are:

```text
NODE_BACKLOG
NODE_LIVE
NODE_DISCONNECTED
```

Only these sensor and node event types are sent to frontend popups. Internal
events such as `DUPLICATE_MESSAGE`, `SAMPLE_SEQUENCE_GAP`,
`OUT_OF_ORDER_MESSAGE`, MQTT diagnostics, and database diagnostics remain
backend/database events and do not become sensor popups.

Each WebSocket event uses the existing PostgreSQL event identifier:

```json
{
  "type": "event",
  "event": {
    "id": 123,
    "node_id": "node-001",
    "event_type": "SENSOR_DISCONNECTED",
    "occurred_at": "2026-08-18T04:58:53+00:00",
    "details": {}
  }
}
```

The frontend notifications currently:

- remain visible for 15 seconds unless manually closed;
- insert new notifications at the top;
- keep a maximum of five visible notifications;
- remove the oldest notification when a sixth arrives;
- animate insertion, replacement, stack reflow, and closing with a motion
  style inspired by macOS notifications;
- respect `prefers-reduced-motion: reduce`;
- deduplicate by `event.id`;
- remain presentation only and do not replace the PostgreSQL event history.

`NODE_LIVE` includes sensor status context from the same payload, including
the list of `disconnected_sensors`. This distinguishes node availability from
individual sensor availability.

## 45.4 Investigation — BME280, BMP280, and ADS1115 behavior

The reported observation was:

```text
BME280 disconnected
    -> BME280 event
    -> BMP280 event
    -> ADS1115 A0/A1/A2/A3 events

after BME280 reconnection
    -> BME280 and BMP280 appear available
    -> ADS1115/MQ readings do not resume until ESP32 physical restart
```

The backend code classifies BME280, BMP280, and each ADS1115 channel
independently. It does not contain a rule that disconnecting BME280 must
disconnect BMP280 or ADS1115. Therefore, simultaneous events are consistent
with the ESP32 publishing one or more payloads in which those components were
all null or invalid.

The backend also does not remove MQ readings after an environmental-sensor
event. A missing MQ record after reconnection must be distinguished by
inspecting the received payload and persistence metadata:

```text
measurements.payload
message_instances.payload
message_instances.ingestion_status
boot_counter
sample_sequence
server_received_at
adc.channels
mq
```

The current repository has no ESP32 firmware source or raw MQTT payload log
for this incident. Consequently, the backend can establish how it classified
the received JSON, but it cannot prove the hardware cause from this repository
alone.

The strongest current engineering hypothesis is an ESP32/I2C acquisition
failure affecting the shared bus or acquisition cycle, because the firmware
reported the known `Wire.cpp` error and ADS1115 acquisition resumed only after
a physical ESP32 restart. This remains a hypothesis until firmware-side logs
and raw payloads establish the exact sequence.

## 45.5 Known firmware/hardware error and responsibility boundary

Known reported error after a 3.3 V power failure:

```text
421982][E][Wire.cpp:513] requestFrom(): i2cRead returned Error 263
```

Observed or suspected effects:

- the ESP32 can stop completing the measurement cycle;
- the server receives no further telemetry or receives incomplete/null sensor
  values;
- ADS1115 channels may remain unavailable after environmental sensors appear
  to recover;
- the server silence monitor may persist one `NODE_DISCONNECTED` event;
- a physical ESP32 restart may restore acquisition.

This is a known future firmware/other-system correction item, not a backend
defect to solve in this repository. The firmware/system owner is responsible
for I2C bus recovery, sensor reinitialization, ADS1115 recovery, and physical
power-rail investigation.

The backend responsibility is limited to:

- preserving every valid received payload, including nulls;
- preserving transport and server timestamps separately;
- recording the observed node silence or state transition;
- exposing the event and payload context for diagnosis;
- avoiding an unverified claim that the 3.3 V rail, I2C bus, BME280, BMP280,
  ADS1115, or firmware is the proven root cause.

The frontend responsibility is limited to:

- showing the backend event as an availability or sensor-state notification;
- distinguishing node disconnection from individual sensor disconnection;
- not converting a popup into a scientific measurement-quality conclusion.

No backend change should add automatic I2C recovery, sensor resets, synthetic
MQ/ADC values, interpolation, or power-rail diagnosis without a separate,
explicit firmware/protocol decision.

## 45.6 Local-network frontend access

The local `.env` currently uses:

```dotenv
API_HOST=0.0.0.0
API_PORT=8000
```

`API_HOST=0.0.0.0` makes Uvicorn listen on all network interfaces of the
development computer. It allows another device on the same local network to
open the frontend using the computer's LAN address:

```text
http://<COMPUTER_LAN_IP>:8000/
```

The server still uses the same FastAPI frontend, REST endpoints, WebSocket
endpoint, MQTT receiver, and database configuration. No separate frontend
server is created.

Operational requirements:

1. The viewing device must be on the same reachable local network.
2. macOS firewall rules must allow inbound TCP access to port `8000` when
   prompted or configured.
3. The client must use the computer's current LAN address, not
   `127.0.0.1` or `localhost`; those names refer to the client device itself.
4. The WebSocket uses the same host and port as the page, so realtime events
   work through the LAN URL without a separate WebSocket port.
5. `0.0.0.0` is a bind address, not a browser URL and not an authentication
   mechanism.
6. This configuration is intended for a trusted private LAN. It must not be
   treated as public Internet exposure or as a substitute for authentication,
   TLS, firewall policy, or access control.

The committed `.env.example` remains conservative with `API_HOST=127.0.0.1`
for local-only development. The ignored local `.env` may use
`API_HOST=0.0.0.0` when LAN visualization is required. Secrets in `.env` must
remain uncommitted and must not be copied into this document.

## 45.7 Verification status and evidence limits

The automated backend tests cover null preservation, independent sensor state,
transition idempotency, node backlog/live/disconnected events, silence
idempotency, and realtime filtering. Inline JavaScript validation has been
performed for both active frontend pages.

The following evidence is not available in this repository for the reported
incident:

- raw MQTT payloads before, during, and after the BME280 failure;
- ESP32 firmware source and I2C recovery logs;
- a live PostgreSQL integration trace for the incident;
- a packet-level MQTT capture proving whether the ESP32 stopped publishing or
  published null/incomplete values.

Therefore, the simultaneous BME280/BMP280/ADS1115 events and the delayed MQ
recovery are currently classified as an ESP32/I2C investigation, with the
backend behavior documented and bounded rather than treated as proven root
cause.

# 46. Eventos — Historical Operational Event Page and Client Pagination

Date of implementation update: **2026-08-18**.

This section records the implementation of the additional `Eventos` page and
the later client-side pagination update. It supersedes the temporary statement
in Section 44.6 that the historical events page was not implemented. The
event taxonomy, persistence model, REST contract, WebSocket contract, and
metrological boundaries described in previous sections remain unchanged.

## 46.1 Scope and source of truth

The page is implemented at:

```text
src/enose_server/frontend/eventos.html
```

It is an operational history view for the same event notifications already
used by the realtime frontend. It is not a second event-generation system,
not a PostgreSQL diagnostics console, and not a scientific quality-analysis
view.

The page displays only the approved realtime notification types:

```text
SENSOR_DISCONNECTED
SENSOR_CONNECTED
NODE_BACKLOG
NODE_LIVE
NODE_DISCONNECTED
```

The following remain excluded from the page because they are ingestion or
transport diagnostics rather than frontend notification events:

```text
DUPLICATE_MESSAGE
SAMPLE_SEQUENCE_GAP
OUT_OF_ORDER_MESSAGE
MQTT_ERROR
DATABASE_ERROR
```

This distinction is intentional. Operational event history may describe
availability, sensor transitions, and delivery recovery, but it must not turn
transport diagnostics into claims about chemical measurement validity.

## 46.2 Backend endpoint and repository functions

The page consumes the existing endpoint:

```text
GET /api/events
```

The endpoint returns at most the latest 50 approved realtime events:

```json
{
  "count": 2,
  "events": [
    {
      "id": 123,
      "node_id": "node-001",
      "event_type": "NODE_DISCONNECTED",
      "occurred_at": "2026-08-18T04:58:53+00:00",
      "details": {}
    }
  ]
}
```

The endpoint does not accept pagination parameters. The API still performs
one historical query, and all display pagination occurs in the browser.

The implementation surface is:

### `src/enose_server/sensor_events.py`

`REALTIME_EVENT_TYPES` remains the single conceptual whitelist used to
identify events suitable for frontend notification delivery.

### `src/enose_server/repository/postgres.py`

`PostgresTelemetryRepository.recent_events(limit=50)`:

- queries the existing `events` table;
- filters with the realtime event whitelist;
- orders by `occurred_at DESC, id DESC`;
- bounds the result to 50 events;
- returns the existing PostgreSQL event `id`;
- preserves `node_id`, `event_type`, `occurred_at`, and JSONB `details`.

`_as_details_dict()` normalizes JSONB details returned by the driver so the
historical REST response has the same structured details shape as realtime
WebSocket notifications.

### `src/enose_server/repository/memory.py`

`InMemoryTelemetryRepository.recent_events(limit=50)` mirrors the same
whitelist and limit for local operation and tests. PostgreSQL remains the
production source of truth.

### `src/enose_server/repository/protocol.py`

The `TelemetryRepository` protocol includes `recent_events(limit=50)` so both
repository implementations expose the same API contract.

### `src/enose_server/api/routes.py`

The `/events` route calls `repository.recent_events()` and returns the
historical event envelope without modifying event data or requesting any
telemetry payload.

## 46.3 Frontend connection and page behavior

`eventos.html` uses vanilla JavaScript and connects only to the backend:

```text
GET /api/events  -> initial historical event set
/api/ws          -> optional realtime event updates
```

The page never connects directly to MQTT, HiveMQ, or PostgreSQL.

The initial REST response is filtered by `REALTIME_EVENT_TYPES`, ordered by
`occurred_at DESC` and then `id DESC`, and stored locally with the existing
50-event limit. WebSocket events are accepted only when:

1. the envelope has `type: "event"`;
2. the event type belongs to `REALTIME_EVENT_TYPES`;
3. `event.id` exists;
4. no existing event has the same `event.id`.

Event identity is exclusively `event.id`. The frontend does not deduplicate
by timestamp, node, event type, text, or details.

The following helper functions define the page behavior:

- `eventTime(value)` formats server event time for display while retaining the
  original ISO value in the HTML `datetime` and technical details.
- `eventSummary(event)` creates a concise operational description from the
  event type and existing details.
- `getSensorNames(event)` reads the existing sensor fields, including
  `sensor_id`, `sensor_label`, `sensor_name`, `disconnected_sensors`, and
  `connected_sensors`.
- `eventMatches(event)` applies the existing category and node filters.
- `sortEvents(list)` preserves the required timestamp and event-id ordering.
- `mergeEvent(event)` inserts a new approved event, deduplicates by `event.id`,
  sorts the history, and retains at most 50 events.
- `renderEventContext(...)` and `renderEventDetailCells(...)` render only
  metadata already present in the event envelope.
- `renderDetails(event, index)` preserves the expandable technical details
  behavior and does not request a complete telemetry payload.
- `renderEvent(event, index)` renders one event row using the established
  semantic colors and typography.
- `renderEvents()` coordinates filtering, page validation, visible rows,
  details controls, and pagination.
- `acceptApiEvents(incomingEvents)` merges REST history with any realtime
  events already received, deduplicating exclusively by `event.id`.
- `loadEvents()` performs the single REST request and preserves the existing
  loading, error, and API status behavior.
- `handleSocketMessage(message)` validates realtime envelopes and delegates
  approved events to the existing render path.
- `connectWebSocket()` retains the existing connection, status, and retry
  behavior.

## 46.4 Client-side pagination decision

The page loads the complete set returned by `/api/events` but displays only
10 filtered events at a time. This is intentionally client-side pagination;
the backend endpoint is not changed and no `page` query parameter is sent.

The active constants and state are:

```javascript
const EVENTS_PER_PAGE = 10;
let currentPage = 1;
```

Pagination helpers are:

- `getTotalPages(visible)` calculates
  `Math.ceil(visible.length / EVENTS_PER_PAGE)`;
- `getCurrentPageEvents(visible)` selects the active block after sorting and
  filtering;
- `renderPagination(totalPages)` renders compact previous, numeric, and next
  controls beneath the event list.

The processing order is:

```text
REST/WebSocket event set
    -> realtime whitelist
    -> occurred_at DESC, id DESC ordering
    -> active visual filters
    -> total-page calculation
    -> current-page validation
    -> selection of 10 rows
    -> rendering
```

The page counts follow this fixed rule:

```text
0 events       -> 0 pages
1-10 events    -> 1 page
11-20 events   -> 2 pages
21-30 events   -> 3 pages
31-40 events   -> 4 pages
41-50 events   -> 5 pages
```

Pagination controls are hidden when there are zero or ten or fewer visible
events. The previous control is disabled on page 1, the next control is
disabled on the last page, and numeric buttons select their page directly.

The event counter continues to report the filtered total and also reports the
visible interval, for example:

```text
47 eventos visualizados · Mostrando 1-10 de 47
47 eventos visualizados · Mostrando 41-47 de 47
```

## 46.5 Filter and WebSocket pagination semantics

Changing any existing filter resets `currentPage` to 1 before rendering:

- `Todos`;
- `Nodos`;
- `Sensores`;
- `LIVE / BACKLOG / DISCONNECTED`;
- the node selector.

The page recalculates the filtered total, number of pages, visible interval,
and active rows after every filter change. Empty pages are never rendered.

Realtime insertion deliberately does not force page 1. When a new approved
WebSocket event arrives:

- the event is inserted into the local history;
- duplicate IDs are ignored;
- the 50-event limit remains active;
- ordering and page count are recalculated;
- page 1 remains page 1 when already selected;
- another selected page remains selected when it is still valid;
- if the selected page becomes invalid, it is clamped to the last valid page.

This preserves the operator's current context and prevents an unexpected
screen jump while still keeping the newest event available on page 1.

## 46.6 Preservation and operational boundaries

The page is a renderer of persisted server events. It does not:

- create events locally;
- infer a disconnect from a browser timer;
- rewrite event timestamps;
- alter `event.id`;
- request full telemetry payloads;
- interpolate or correct sensor values;
- classify a transport event as scientific measurement failure.

The existing event details remain expandable. Details are read from
`event.details` and may include node alias, node state, previous state,
delivery type, server timestamp, device timestamp, boot counter, sample
sequence, sensor status, disconnected sensors, reason, and measurement
values when those fields were persisted by the backend.

This preserves the distinction between:

```text
primary observation
    != sensor state transition
    != node availability state
    != transport diagnostic
```

The page therefore supports diagnosis and monitoring without silently
changing the scientific record.

## 46.7 Visual and navigation decisions

The page keeps the established E-NOSE Phase II visual system:

- existing light and dark theme tokens;
- shared `enose-theme` localStorage preference;
- existing semantic colors for connected, recovery, disconnected, and absent
  states;
- existing typography, borders, spacing, footer, header, and navigation;
- compact controls rather than dashboard-style pagination cards;
- responsive layout without horizontal scrolling.

The pagination control is intentionally a small inline navigation beneath the
event list. It uses the same border, hover, active, disabled, and theme
behavior as the existing filter controls.

The page is linked from the monitor and node-history views. No API route,
backend architecture, event type, WebSocket envelope, or theme contract is
changed by the pagination update.

## 46.8 Verification and known limits

The event page implementation was verified with:

- `node --check` on the inline script;
- browser verification of `/api/events` returning HTTP 200;
- browser verification of `/api/ws` connection and realtime status;
- 23-event synthetic history: 10 rows on page 1, 3 rows on page 3;
- filter reset to page 1 and recalculation of available pages;
- 50-event synthetic history: five pages and 10 rows on the final page;
- realtime insertion while viewing page 3 without forcing page 1;
- invalid-page clamping after the filtered history shrinks;
- expandable technical details on a paginated row;
- mobile verification at 390px without horizontal overflow;
- `git diff --check`;
- the complete backend test suite, currently 17 passing tests.

The known Starlette/httpx deprecation warning remains an environment
dependency warning. It is unrelated to the event endpoint, event pagination,
WebSocket behavior, telemetry preservation, or the metrological data model.

## 46.9 Sensor Event Scope and Telegram Sensor Identity

Date of implementation update: **2026-08-18**.

This update clarifies the boundary between node-level availability events and
individual sensor transition events. It also records the Telegram formatting
correction that exposes the affected sensor for individual sensor events.

### 46.9.1 Operational problem

When an ESP32 node became unavailable, the incoming payload could report all
sensor values as null or invalid. Comparing that payload directly with the
previous connected payload produced a cascade of individual
`SENSOR_DISCONNECTED` events. When the node recovered, the inverse comparison
could produce a cascade of `SENSOR_CONNECTED` events.

That interpretation is not operationally useful. A node transport transition
must not be represented as simultaneous independent sensor failures or
recoveries when the server cannot observe the sensors during the node outage.

### 46.9.2 Sensor transition decision

`sensor_transition_events(previous_payload, current_payload)` now returns no
individual sensor events whenever either side of the comparison has node state
`DISCONNECTED` according to `node_state(payload)`. The repositories also pass
the persisted previous node state and the current state explicitly, so a
silence-monitor `NODE_DISCONNECTED` event remains authoritative even when the
last payload before silence reported stale or misleading WiFi/MQTT flags.

`node_state(payload)` classifies a payload as `DISCONNECTED` when reported
WiFi/MQTT connectivity is unavailable or when every sensor component present
in the payload has lost its primary numeric measurement. The latter is a
conservative acquisition-availability heuristic for simultaneous total sensor
loss; one null or invalid sensor does not disconnect the node.

The active rule is:

```text
node available -> node DISCONNECTED
    => NODE_DISCONNECTED only

node DISCONNECTED -> node available
    => NODE_LIVE, NODE_BACKLOG, or the applicable node event only

node remains available on both observations
    => SENSOR_CONNECTED / SENSOR_DISCONNECTED transitions may be emitted
```

This means:

- a node outage is diagnosed at node level;
- no individual sensor cascade is created during that outage;
- simultaneous loss of all reported sensor components produces one node-level
  transition instead of one event per sensor;
- a sensor event remains meaningful when telemetry is available before and
  after the transition;
- null or invalid sensor values are still preserved in the original payload;
- this rule does not infer the physical cause of a node outage.

The node-level event remains a transport/availability observation. It does not
prove a power-rail failure, firmware failure, I2C failure, or scientific
measurement failure.

### 46.9.3 Telegram sensor identity correction

`src/enose_server/telegram_service.py` now identifies the affected sensor for
individual sensor events using the existing event fields, in this order:

```text
event.sensor_label
event.sensor_id
details.sensor_label
details.sensor_id
```

Existing list fields remain supported:

```text
details.disconnected_sensors
details.connected_sensors
details.recovered_sensors
```

Telegram messages for `SENSOR_DISCONNECTED` and `SENSOR_CONNECTED` therefore
include the concrete sensor name, such as `BME280`, `MQ31`, `DS18B20:MQ31`, or
`ADS1115:A0`, when that identity is present in the persisted event. The
notifier still does not query PostgreSQL, create events, infer sensor state,
or modify the original event.

`device_timestamp` is formatted through the same timestamp formatter used for
the Telegram event `Time` field. ISO values such as
`2026-08-18T11:59:58Z` are therefore displayed as
`2026-08-18 11:59:58`, improving readability without changing the original
event detail or stored payload.

The notification remains an asynchronous side effect scheduled after the
existing WebSocket broadcast. Telegram failures remain contained and cannot
block ingestion, persistence, or realtime delivery.

### 46.9.4 Verification

The tests now cover:

- suppression of individual sensor transitions when a node disconnects;
- suppression of individual sensor transitions when a node reconnects;
- repository-level `LIVE -> DISCONNECTED -> LIVE` transitions without sensor
  cascades;
- total simultaneous sensor loss classified as node-level unavailability;
- preservation of ordinary sensor transitions while the node remains
  available;
- Telegram identification of a sensor from `details.sensor_id` and
  `details.sensor_label`.
- Telegram formatting of `device_timestamp` with the same readable format as
  the event time.

The complete backend test suite and the existing Starlette/httpx environment
warning remain independent of this event-scope correction.

# 47. Telegram Bot — Operación y Validación

Date of documentation update: **2026-08-18**.

This section records the current Telegram integration and the local account
validation performed after the initial implementation described in Section 21.
It is additive and does not change telemetry persistence, event generation, or
the WebSocket contract.

## 47.1 Implementation surface

The integration is intentionally small and uses the existing event pipeline:

```text
persisted realtime event
    -> main.broadcast_events()
    -> WebSocket broadcast
    -> asynchronous TelegramNotifier.send_event()
    -> Telegram Bot API sendMessage
```

The implementation is contained in:

```text
src/enose_server/telegram_service.py
src/enose_server/main.py
src/enose_server/config.py
.env.example
.env (local and ignored; never commit)
```

`TelegramNotifier`:

- enables delivery only when `TELEGRAM_ENABLED`, bot token, and chat ID are
  all present;
- creates one reusable `httpx.AsyncClient` during application startup;
- sends `sendMessage` requests with `parse_mode=HTML`;
- escapes event content with `html.escape()` before formatting;
- closes the HTTP client during application shutdown;
- logs and contains network errors, HTTP errors, and Telegram API rejection
  responses;
- never queries PostgreSQL, creates events, or changes the original event.

`main.broadcast_events()` remains the only integration point. Only event types
in `REALTIME_EVENT_TYPES` can produce Telegram tasks:

```text
SENSOR_DISCONNECTED
SENSOR_CONNECTED
NODE_BACKLOG
NODE_LIVE
NODE_DISCONNECTED
```

Internal ingestion and transport diagnostics remain persisted backend events
and do not generate Telegram messages.

## 47.2 Configuration

The editable local parameters are:

```dotenv
TELEGRAM_ENABLED=false
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

The local `.env` may contain the real token and chat ID, but it is a secret
configuration file and must remain ignored by Git. Neither the real token nor
the real chat ID may be copied into `AGENTS.md`, `.env.example`, source code,
logs, tests, or screenshots.

When the token or chat ID is missing, Telegram is disabled safely even if
`TELEGRAM_ENABLED=true`. Missing Telegram configuration must not prevent
FastAPI, MQTT, PostgreSQL, WebSocket, or the frontend from starting.

## 47.3 Chat ID semantics

A personal `chat_id` normally remains stable for the same Telegram account and
private conversation with the bot. It is not a universal account identifier.
A different private conversation, group, supergroup, or channel has a
different `chat_id`; group and channel IDs are commonly negative. If a bot is
moved to another chat, configure the ID of that destination instead.

To obtain an ID without exposing credentials:

1. Send `/start` to the bot, or send a message in the target group/channel.
2. Call the Bot API `getUpdates` using the local token.
3. Read `message.chat.id` from the update.
4. Store only that value in the local `.env`.

If a webhook is configured, `getUpdates` may not return messages until the
webhook is removed or the bot is configured for polling updates. The server's
outgoing `sendMessage` integration does not require polling.

## 47.4 Validation performed

The following checks were completed without exposing the bot token:

- configuration loaded successfully with Telegram disabled and empty values;
- the notifier was tested with a simulated successful HTTP response;
- URL construction, chat ID forwarding, `parse_mode=HTML`, timestamp
  formatting, and HTML escaping were verified;
- a simulated Telegram response with `ok=false` did not propagate an
  exception;
- the complete backend suite passed with 17 tests;
- the configured bot token was later confirmed valid through `getUpdates`;
- one local private chat ID was found and configured locally, but its numeric
  value is intentionally not recorded here.

The first real notification is produced only after the server is restarted
with Telegram enabled and a persisted realtime event occurs. Telegram delivery
is a notification side effect; successful persistence and WebSocket delivery
remain independent of Telegram availability.

## 47.5 Current limitation

Telegram send tasks are created asynchronously with `asyncio.create_task()`.
They are deliberately not awaited in the telemetry path, but they are not yet
tracked as a task set during shutdown. A future lifecycle hardening change may
track pending Telegram tasks and wait briefly for them before closing the HTTP
client. This is a delivery-lifecycle improvement and must not block ingestion
or alter event semantics.

## 47.6 Device timestamp presentation update

Date of implementation update: **2026-08-18**.

`TelegramNotifier._format_event()` now formats `details.device_timestamp`
through the same `_format_timestamp()` helper used by the event `Time` field.
This changes presentation only:

```text
2026-08-18T11:59:58Z -> 2026-08-18 11:59:58
```

The original device timestamp remains unchanged in the persisted event and
telemetry payload. The decision improves operator readability in Telegram
while preserving the distinction between device time and server reception
time.

The regression test verifies that both `Time` and `Device time` use the same
human-readable format. No Telegram API, event identity, event taxonomy,
payload structure, or asynchronous delivery behavior was changed.

# 48. Firmware Limitation — No Flash Buffering When Application Server Is Down

Date of documentation update: **2026-08-18**.

This section records an observed ESP32-side limitation. It is not a defect in
the FastAPI, PostgreSQL, MQTT receiver, WebSocket, or Telegram implementation
of this repository. The correction belongs to the ESP32 firmware and the
end-to-end system protocol.

## 48.1 Observed behavior

When the application server is powered off or otherwise unavailable:

```text
ESP32 WiFi connection       remains active
ESP32 MQTT broker session   may remain active
FastAPI application         unavailable
ESP32 flash buffering       does not start
telemetry during outage     is not retained for later upload
```

The ESP32 can therefore appear connected to WiFi and to the MQTT broker while
the backend application is not receiving, persisting, or acknowledging
telemetry. If the server remains down, observations generated during that
interval are currently lost instead of being saved in flash and published
later as backlog data.

## 48.2 Event and state consequence

The current connectivity indications represent different layers and must not
be conflated:

```text
WiFi connected
    != MQTT broker connection alive
    != FastAPI application available
    != telemetry persisted in PostgreSQL
```

Because the WiFi and MQTT connections can remain established while FastAPI is
down, the ESP32 does not necessarily observe a connection-state transition.
Consequently:

- the firmware does not enter its flash-buffering path;
- no MQTT disconnect event is necessarily generated;
- no immediate backend `NODE_DISCONNECTED` event can be persisted while the
  backend process is down;
- restarting the backend may only resume reception of new live publications;
- the missing interval cannot be reconstructed by this backend after the fact
  when the ESP32 did not preserve those observations.

This explains why a server power-cycle or application outage may fail to
activate the expected server-connection or recovery logic even though the
system is not actually persisting data end to end.

## 48.3 Responsibility boundary

The current backend cannot solve this condition without receiving a message
or an explicit application-level signal. It must not:

- fabricate missing measurements;
- infer exact lost samples from timestamps or sequence gaps alone;
- claim that MQTT connectivity proves server persistence;
- modify the original telemetry to compensate for the missing interval;
- silently classify the missing interval as a scientific sensor failure.

The server can only preserve and expose telemetry that arrives. Once the
backend is available again, it may detect node silence or sequence gaps from
the observations it receives, but those diagnostics do not recover payloads
that were never buffered by the ESP32.

## 48.4 Firmware/system investigation

The firmware work should evaluate an application-level availability mechanism
separate from WiFi and MQTT transport state. Candidate designs include:

- a server/application heartbeat or acknowledgement that confirms the
  telemetry reached the backend path;
- a bounded flash queue that starts buffering when that application-level
  acknowledgement is absent, even if WiFi and MQTT remain connected;
- sequence-preserving replay after recovery using the existing `BACKLOG`
  delivery context;
- explicit diagnostics distinguishing broker delivery from backend
  persistence/acknowledgement.

These are investigation directions, not a finalized protocol decision. Any
future implementation must preserve the original payload, node boot counter,
sample sequence, device timestamp, and acquisition context. It must also
avoid treating a missing server acknowledgement as proof of a sensor or
chemical measurement failure.

Until the firmware/system correction is implemented, the absence of a
`NODE_DISCONNECTED` transition during this scenario must not be interpreted
as evidence that the server received or persisted the measurements.

# 49. Eventos — Historical Node Navigation Fix

Date of implementation update: **2026-08-18**.

This section records the correction for the broken navigation from
`eventos.html` to the live historical node view.

## 49.1 Cause of the failure

The `Histórico de nodo` link in `eventos.html` previously pointed to:

```text
/node-history.html
```

However, `node-history.html` requires the selected node in the query string:

```text
/node-history.html?node_id=node-001
```

Without `node_id`:

- `nodeId` was empty;
- `loadLiveNode()` returned without requesting the node projection;
- `loadHistory()` returned without requesting historical rows;
- no `/api/nodes/{node_id}` or `/api/nodes/{node_id}/history` request was made;
- the WebSocket could connect but discarded telemetry because no incoming
  node could match an empty identifier.

The failure was therefore a frontend navigation-contract mismatch, not a
FastAPI, PostgreSQL, MQTT, or WebSocket transport failure.

## 49.2 Implemented solution

`eventos.html` now gives the navigation link the stable identifier
`history-link` and updates its URL through `updateHistoryLink()`:

```text
selected node filter
    -> selected node_id

otherwise
    -> first node_id available in the event history

otherwise
    -> node-001 fallback
```

The generated URL always has the required form:

```text
/node-history.html?node_id={encoded_node_id}
```

The link is refreshed when:

- the event history is rendered;
- the node filter changes;
- a realtime event adds a node to the local history.

The fallback does not invent telemetry or modify event data. It only prevents
the navigation control from producing a route that the historical page cannot
interpret before any event has been loaded.

No backend route, API contract, event type, WebSocket envelope, node-history
logic, persistence behavior, or theme behavior was changed.

## 49.3 Verification

The fix was verified with multiple checks:

- inline JavaScript passed `node --check`;
- initial empty history generated
  `/node-history.html?node_id=node-001`;
- a synthetic history whose first node was `node-002` generated the matching
  `node-002` URL;
- changing the node selector updated the URL to the selected node;
- navigating to `node-002` produced requests for:
  `/api/nodes/node-002` and
  `/api/nodes/node-002/history?page=1&page_size=50&range_window=max`;
- the historical page opened its WebSocket with `nodeId=node-002`;
- `git diff --check` completed without errors;
- the complete backend test suite remained passing.

# 50. Backlog Recovery — Visual State Before Realtime Notification

Date of documentation update: **2026-08-18**.

This section records a known timing behavior under investigation. No code
change is authorized by this documentation entry. The behavior must be
confirmed with reception, persistence, and notification timestamps before
changing the implementation.

## 50.1 Observed behavior

During recovery of buffered ESP32 observations, the frontend may show:

```text
RECUPERANDO BACKLOG
```

before the `NODE_BACKLOG` popup appears. Telegram may also receive the
corresponding notification later than the visual backlog state.

This is possible because the frontend derives the temporary visual state
directly from the received telemetry payload:

```json
{
  "delivery": {
    "type": "BACKLOG"
  }
}
```

The visual state is therefore not proof that the persisted `NODE_BACKLOG`
event has already been created or delivered.

## 50.2 Current backend ordering

The current processing path is:

```text
MQTT reception
    -> repository.save(message)
    -> PostgreSQL transaction
    -> WebSocket telemetry payload broadcast
    -> WebSocket event broadcast
    -> asynchronous Telegram send task
```

The relevant integration point is `main.process_telemetry()` followed by
`main.broadcast_events()`.

The frontend can display `RECUPERANDO BACKLOG` after receiving the telemetry
payload. The event and Telegram paths occur only after `repository.save()`
returns successfully.

## 50.3 `out_of_order` interaction

Backlog observations can have a lower `sample_sequence` than the latest live
observation already persisted. PostgreSQL classifies such a message as:

```text
ingestion_status = out_of_order
```

The current repository intentionally does not generate node or sensor
transition notifications inside the `out_of_order` branch. Consequently, the
following sequence is possible:

```text
BACKLOG payload received
    -> frontend shows RECUPERANDO BACKLOG
    -> observation is retained and classified out_of_order
    -> no NODE_BACKLOG notification for that message
```

This is the principal current hypothesis for a delayed or apparently missing
backlog popup. A later notification may correspond to a later accepted
message or a different state transition, not necessarily to the first
backlog payload shown by the frontend.

The original observation is still preserved. `DUPLICATE_MESSAGE`,
`SAMPLE_SEQUENCE_GAP`, and `OUT_OF_ORDER_MESSAGE` retain their existing
diagnostic semantics and must not be silently changed while investigating
this timing behavior.

## 50.4 Telegram timing

Telegram is scheduled only after the existing WebSocket event broadcast:

```python
asyncio.create_task(telegram_notifier.send_event(event))
```

The notifier is intentionally asynchronous so Telegram cannot block MQTT
ingestion, persistence, or frontend realtime delivery. It uses a reusable
`httpx.AsyncClient` with a 10-second request timeout.

Therefore, a Telegram delay may originate from:

- delayed event creation after the persistence transaction;
- a slow WebSocket broadcast to one of the connected clients;
- asynchronous task scheduling;
- network latency or Telegram API processing;
- the HTTP timeout or a contained Telegram error.

Telegram is not the source of truth and does not acknowledge persistence.
PostgreSQL event rows and their `events.id` remain authoritative.

## 50.5 Evidence required before implementation changes

Before modifying this behavior, compare timestamps for the same backlog
transition:

```text
[MQTT_RX] timestamp
node_id
boot_counter
sample_sequence
delivery=BACKLOG
server_received_at
measurements/message_instances ingestion_status
events.event_type
events.occurred_at
WebSocket reception time
Telegram task/send time
```

The investigation must distinguish these cases:

1. The payload itself arrived late.
2. PostgreSQL persistence was slow.
3. The payload arrived promptly but was `out_of_order`, so no node event was
   generated for it.
4. The event was persisted promptly but WebSocket delivery was delayed.
5. The event was broadcast promptly but Telegram delivery was delayed by the
   external API or network.

No implementation change is approved by this section. Any future correction
must preserve the complete backlog payload, its original identity, its
sequence classification, and the distinction between transport diagnostics
and measurement quality.

# 51. PostgreSQL Persistence Hardening — Deployment Gate

Date of implementation update: **2026-08-18**.

This section records the correction of the PostgreSQL persistence blocker
identified during the pre-deployment review. It supersedes the earlier
intermediate notes that described PostgreSQL schema alignment as manual and
the database path as insufficiently guarded.

## 51.1 Failure identified

Before this update, the application could start with
`DATABASE_ENABLED=false` and select `InMemoryTelemetryRepository`. That mode
is valid for local development, but a production restart would discard
measurements, node projections, and events. There was no configuration barrier
preventing an accidental production deployment in memory.

The readiness endpoint also reported `status: ok` from the repository type
without checking that PostgreSQL was currently reachable. Finally, the schema
bootstrap used `CREATE TABLE IF NOT EXISTS`, which did not update an existing
database created with older `NOT NULL` constraints on `device_timestamp`.

These failures were operationally dangerous because the application could
appear available while either using non-persistent storage or being unable to
accept valid backlog observations with missing device time.

## 51.2 Implemented protections

### Configuration gate

`src/enose_server/config.py` now validates that:

- `APP_ENV=production` requires `DATABASE_ENABLED=true`;
- an enabled database has an explicit PostgreSQL username and password in
  `DATABASE_URL`;
- pool sizes are positive and ordered correctly;
- the Python default for `DATABASE_URL` is empty rather than a misleading
  unauthenticated local URL.

The in-memory repository remains available for local development and tests.
This preserves fast feedback without allowing that convenience mode to cross
the production boundary.

### Persistence readiness

`TelemetryRepository` now exposes `healthcheck()`. The PostgreSQL repository
executes `SELECT 1`; the memory repository returns successfully for local
operation. `GET /api/health` returns HTTP 503 with
`Persistence unavailable` when the configured persistence layer cannot be
checked.

The FastAPI lifespan still opens PostgreSQL and applies the schema before
MQTT starts. If startup or schema setup fails, the pool is closed and the
process does not enter its serving state.

### Versioned schema alignment

The PostgreSQL repository creates `schema_migrations` and applies migration 1
inside the startup transaction. Migration 1 makes
`measurements.device_timestamp` and
`message_instances.device_timestamp` nullable. It is idempotent and does not
rewrite payload JSONB, reconstruct timestamps, or change observation identity.

This is intentionally a minimal migration layer for the current blocker. Any
future schema change requires an additional reviewed migration; modifying the
bootstrap SQL alone is not sufficient for an existing production database.

## 51.3 Justification

The production configuration gate protects the primary data-integrity
requirement: a server must not claim to be the campaign backend while storing
observations only in process memory.

The database readiness query distinguishes process availability from storage
availability. A successful HTTP response without a usable PostgreSQL
connection would falsely suggest that telemetry can be persisted.

The nullable timestamp migration preserves the distinction between missing
device time and server reception time. Backlog payloads with an empty device
timestamp remain recoverable in JSONB, while `server_received_at` remains an
independent server-generated value.

## 51.4 Validation evidence

The current validation includes:

- full local suite: **31 passed, 1 skipped**;
- real PostgreSQL integration: **1 passed** with
  `RUN_POSTGRES_INTEGRATION=1`;
- integration checks for connection, migration version, nullable timestamp
  columns, canonical insertion, duplicate audit, and cleanup of the dedicated
  test node;
- Python compilation of all changed modules;
- editor diagnostics with no errors.

The known Starlette/httpx deprecation warning is an environment dependency
warning and is unrelated to PostgreSQL persistence.

## 51.5 Remaining deployment gates

The following are not silently considered solved by this code change:

- restoration drill in a disposable database using a separate administrative
  connection;
- retention policy and storage capacity monitoring;
- deployment supervision and external alerting;
- reviewed migrations for future schema evolution.

The backup script was executed successfully against the configured local
PostgreSQL database and produced a custom archive, SHA-256 manifest, and a
successful `pg_restore --list` validation without printing credentials. The
restore drill could not yet run because `RESTORE_ADMIN_DATABASE_URL` is not
configured. Before a longitudinal campaign, the operator must configure that
separate administrative connection, run the isolated restore verification,
and record its result. The application preserves and validates observations,
but it does not create backups during telemetry ingestion.

## 51.6 Backup and restore operational decisions

Date of operational implementation: **2026-08-18**.

### Decision 1 — Backup is external to FastAPI

Backups are implemented in:

```text
scripts/postgres_tools.py
scripts/postgres_backup.py
scripts/postgres_restore_verify.py
```

`main.py`, MQTT callbacks, and the telemetry transaction do not invoke these
scripts. This prevents a slow disk or backup operation from blocking
acquisition, persistence, WebSocket delivery, or shutdown. It also keeps
backup credentials and database-administration permissions outside the
application runtime.

### Decision 2 — Use PostgreSQL custom format

Backups use `pg_dump --format=custom` rather than plain SQL. The custom format
supports `pg_restore --list`, `--exit-on-error`, selective inspection, and
controlled restoration without requiring the application to parse or rewrite
the preserved JSONB payloads.

### Decision 3 — Use a consistent exported snapshot

The backup opens a read-only `repeatable read` transaction, exports a
PostgreSQL snapshot, records table counts from that snapshot, and passes the
snapshot to `pg_dump`. The archive and its manifest therefore describe the
same database state even while telemetry continues arriving.

This is required for traceability: counts and payload rows must refer to one
coherent observation state, not to an arbitrary mixture of moments during a
live campaign. The backup does not require stopping MQTT or FastAPI.

### Decision 4 — Protect backup artifacts

The output directory must be outside the repository. Archive names are
timestamped and existing names are never overwritten. The archive is first
written as a hidden partial file, validated with `pg_restore --list`, renamed
atomically, and accompanied by a SHA-256 manifest. Any failure removes the
partial archive and manifest.

Backup paths and extensions are also ignored by Git as a second protection
against committing telemetry or operational artifacts.

### Decision 5 — Never expose the database password to subprocess arguments

The scripts parse the connection URL in memory and create a temporary
`PGPASSFILE` with mode `0600`. The password is not placed in the `pg_dump`,
`pg_restore`, or shell command arguments, and the temporary file is deleted
after the subprocess exits. Errors and successful output are sanitized and do
not print the URL, password, or manifest contents.

### Decision 6 — Restore only into an isolated temporary database

The restore verifier requires `RESTORE_ADMIN_DATABASE_URL`, separate from the
ingestion connection. It generates a database name beginning with
`enose_restore_check_`, rejects invalid archive paths and filenames, verifies
the checksum before creating the database, and restores with
`--exit-on-error --single-transaction --no-owner --no-acl`.

After verification, the temporary database is terminated and dropped in a
`finally` path, including failure paths. The verifier has no option to choose
an arbitrary production database as its destination.

The administrative account must be supplied by the deployment operator through
a secret manager or job environment. It must not be placed in `.env.example`,
source code, Git history, logs, or this document. The account should be
separate from the ingestion role and limited to the permissions required for
the disposable restore drill.

### Decision 7 — Verify structure and data invariants

The restore verifier checks:

- archive checksum and manifest identity;
- expected tables and `schema_migrations`;
- exact table counts from the exported snapshot;
- nullable `device_timestamp` columns;
- expected indexes;
- valid JSONB object payloads;
- allowed `message_instances.ingestion_status` values.

These checks are deliberately read-only against the restored database and do
not infer scientific validity from sensor values. They establish that the
stored observations and ingestion audit structures survived the backup cycle.

### Decision 8 — Current evidence and unresolved gate

On **2026-08-18**, the backup script completed against the configured local
PostgreSQL database. The custom archive was approximately 1 MB, its manifest
was created, and `pg_restore --list` succeeded. The six backup-security tests,
the full suite (**31 passed, 1 skipped**), and the PostgreSQL integration test
passed.

The restore safety path was also tested with a valid archive and no
`RESTORE_ADMIN_DATABASE_URL`; it stopped before creating any database. A full
restore drill has intentionally not been claimed as successful because the
separate administrative connection is not configured yet.

### Decision 9 — Retention and recovery objectives remain explicit

The code does not silently choose a retention policy or recovery objective.
Before deployment, the operator must define and record:

- backup schedule;
- number of daily and weekly copies;
- encrypted storage location;
- maximum acceptable data loss (RPO);
- maximum acceptable recovery time (RTO);
- disk-capacity and stale-backup alerts;
- date and result of the restore drill.

For this metrological campaign, backup success alone is insufficient evidence
of recoverability. The deployment gate closes only after an isolated restore
has been completed and its evidence retained.

# 52. Terminal Output Logging When Starting `main.py`

Date of implementation update: **2026-09-01**.

## 52.1 Purpose

The direct `main.py` entrypoint now activates an external terminal-output
logger automatically. This provides an operational record of the server run
without changing the telemetry contract, ingestion behavior, persistence
logic, event classification, MQTT operation, or frontend messages.

The behavior is implemented through:

```text
src/enose_server/main.py
scripts/run_server_logged.sh
```

The entrypoint only delegates the process launch to the existing shell
launcher. The launcher then starts the same application module with the same
environment configuration.

## 52.2 Execution behavior

When the application is started directly with:

```bash
PYTHONPATH=src ./.venv/bin/python src/enose_server/main.py
```

`main.py` invokes `scripts/run_server_logged.sh`. The launcher:

- starts `enose_server.main` with the repository virtual environment;
- preserves the existing environment variables and working directory;
- captures both standard output and standard error through `2>&1`;
- displays the output normally in the terminal through `tee`;
- saves the same output in a timestamped log file;
- prefixes displayed lines with server time and elapsed runtime;
- writes a parallel TSV timelapse file containing the timestamp, elapsed
  seconds, and original terminal line;
- returns the application exit code to the caller.

Log files are stored outside the repository by default:

```text
/Users/juanvega/Documents/ChatGPT/E_NOSE_EXPERIMENT_HARNESS/results/server-YYYYMMDD-HHMMSS.log
/Users/juanvega/Documents/ChatGPT/E_NOSE_EXPERIMENT_HARNESS/results/server-YYYYMMDD-HHMMSS.timelapse.tsv
```

The destination may be changed without modifying source code by setting:

```bash
ENOSE_LOG_DIR=/path/to/logs
```

## 52.3 No telemetry or logic modification

This feature is an execution and observability wrapper only. It does not:

- modify received JSON payloads;
- modify timestamps, node identity, boot counter, or sample sequence;
- change validation, duplicate detection, gap detection, or ordering;
- change PostgreSQL transactions or in-memory repository behavior;
- create, remove, or rewrite application events;
- add filtering, interpolation, scientific processing, or derived values;
- alter MQTT credentials, topics, QoS, connection, or reconnect behavior;
- change WebSocket or Telegram messages.

The only generated artifacts are the external `.log` and `.timelapse.tsv`
files. These files contain terminal diagnostics and must not be treated as a
replacement for PostgreSQL telemetry or event records. They may include
operational errors and identifiers already printed by the application, but
the logger does not print complete payloads or credentials unless the
application itself prints them.

The environment variable `ENOSE_TERMINAL_LOG_ACTIVE` is used internally so
that the launcher can invoke `enose_server.main` without the entrypoint
invoking the launcher recursively. It does not affect application behavior.

## 52.4 INSERTED and DUPLICATED review

The persisted log can be inspected without rerunning the server:

```bash
grep '\[DB\]' /Users/juanvega/Documents/ChatGPT/E_NOSE_EXPERIMENT_HARNESS/results/server-YYYYMMDD-HHMMSS.log
grep -c 'result=INSERTED' /Users/juanvega/Documents/ChatGPT/E_NOSE_EXPERIMENT_HARNESS/results/server-YYYYMMDD-HHMMSS.log
grep -c 'result=DUPLICATED' /Users/juanvega/Documents/ChatGPT/E_NOSE_EXPERIMENT_HARNESS/results/server-YYYYMMDD-HHMMSS.log
```

The `[DB]` lines retain the application persistence result. The prefixed
server timestamp indicates when the line was emitted by the running process;
the `.timelapse.tsv` file additionally records elapsed time from startup.
These diagnostics do not replace the authoritative PostgreSQL transaction or
its timestamps.

## 52.5 Entry-point scope

The automatic wrapper applies when the Python file is used as the application
entrypoint. Calling `scripts/run_server_logged.sh` directly remains
supported. The recursion guard ensures that direct and module-based startup
do not create nested launchers or duplicate server processes.

# 53. Known Defect — Node Event Flapping After `boot_counter` Regression

Date of documentation update: **2026-10-01**.

Status: **OPEN — documented, not yet corrected.** No code change is approved
by this section. It records the failure, the evidence, and the root cause so
that the correction can be planned explicitly.

## 53.1 Observed behavior

A new physical node was configured as `node-002` (`NODE_02`). The same
`node.id` had been used previously for digital tests together with the
original `node-001`. The new node starts with a low `boot_counter`
(`boot=1`).

Telemetry is received and inserted correctly, but the node generates an
alternating storm of realtime events every ~5 seconds:

```text
NODE_LIVE          (telemetry)
NODE_DISCONNECTED  (silence_timeout)
NODE_LIVE          (telemetry)
NODE_DISCONNECTED  (silence_timeout)
...
```

Every event reaches the WebSocket popups and Telegram.

## 53.2 Evidence

Server log `server-20261001-143803.log` (external results directory):

```text
14:38:32 [MQTT_RX] seq=0  boot=1 node=node-002 delivery=BACKLOG -> INSERTED
14:38:41 [MQTT_RX] seq=4  boot=1 node=node-002 delivery=LIVE    -> INSERTED
14:38:47 [MQTT_RX] seq=5  boot=1 node=node-002 delivery=LIVE    -> INSERTED
...      (regular ~5 s LIVE stream, seq 4..19, all INSERTED)
```

PostgreSQL state at the time of the incident:

```text
nodes.node-002:
    last_seen_at          = 2026-08-18 20:34:22 -05   (old digital test)
    last_boot_counter     = 77
    last_sample_sequence  = 17

measurements, node-002:
    boot 7   seq 4..66    (2026-08-11, digital test)
    boot 8   seq 4..110   (2026-08-11, digital test)
    boot 77  seq 0..17    (2026-08-18, digital test)
    boot 1   seq 0..19    (2026-10-01, new physical node)  <- inserted OK
```

`events` for `node-002` between 14:38 and 14:40 show 37 rows alternating
`NODE_LIVE (reason=telemetry, boot=1)` and
`NODE_DISCONNECTED (reason=silence_timeout, boot=77, seq=17,
last_message_received_at=2026-08-19T01:34:22Z)`. Every silence event refers to
the August test payload, not to the new node.

## 53.3 Root cause

The observation identity `(node_id, boot_counter, sample_sequence)` did
survive: the new rows were inserted without collision. The defect is in the
**current-state projection**, not in the measurement identity.

`PostgresTelemetryRepository.save()` updates `nodes` with:

```sql
ON CONFLICT (node_id) DO UPDATE SET
    last_seen_at = ..., last_boot_counter = ...,
    last_sample_sequence = ..., last_payload = ...
WHERE (EXCLUDED.last_boot_counter, EXCLUDED.last_sample_sequence)
    >= (nodes.last_boot_counter, nodes.last_sample_sequence)
```

The guard was written to stop out-of-order/backlog messages from moving the
projection backwards. It implicitly assumes that `boot_counter` is monotonic
for the lifetime of a `node_id`. That assumption is false when:

- a new physical device reuses a `node_id` previously used by another device
  or by a test;
- the ESP32 NVS/flash is erased or the firmware is re-flashed and the counter
  restarts.

Because `(1, n) < (77, 17)`, every update for the new node is rejected, and
`last_seen_at` is rejected with it. The failure chain is:

```text
telemetry boot=1 arrives
    -> measurement INSERTED (correct)
    -> previous node state = DISCONNECTED -> NODE_LIVE event
    -> nodes row NOT updated (last_seen_at stays 2026-08-18)
monitor_node_silence() 5 s later
    -> last_seen_at older than NODE_SILENCE_TIMEOUT_SECONDS
    -> latest node event is LIVE -> NODE_DISCONNECTED event
next telemetry
    -> NODE_LIVE again ...
```

Liveness (server reception time) is coupled to payload ordering (device
boot/sequence). They are different quantities and must not share the same
guard.

`InMemoryTelemetryRepository` updates `_latest` unconditionally, which is why
the existing test suite does not reproduce the defect.

## 53.4 Secondary consequences

1. `GET /api/nodes` and the dashboard show the August test payload
   (`boot=77`) as the current state of `node-002`.
2. Sensor transition events compare the new payload against that stale
   `last_payload`.
3. **Future identity collision risk.** Test rows exist for `node-002` at
   boots 7, 8, and 77. When the new device reaches those boot values, any
   matching `sample_sequence` will be classified `duplicated`: the new
   payload is retained in `message_instances`, but no canonical
   `measurements` row is created, and the canonical reference points to the
   old test observation. Gap/out-of-order classification for those boots
   would also be computed against test data. This is a traceability problem,
   not only a display problem.
4. The same projection guard affects any node whose `boot_counter` restarts
   (re-flash, NVS erase, device replacement).

## 53.5 Unrelated finding in the same log

The `httpx` INFO logger prints the full Telegram request URL, which contains
the bot token, into the terminal and into the persisted `.log` /
`.timelapse.tsv` files. This violates Section 23. The existing log files
should be treated as containing a secret, and the token should be rotated
after the logging is corrected.

## 53.6 Open decisions before correction

- Whether liveness (`last_seen_at`) should be updated on every successfully
  persisted reception, independently of the payload-ordering guard.
- Which rule defines the "current" payload when `boot_counter` regresses
  (for example: a non-backlog payload from a different boot replaces the
  projection; within one boot, the sequence guard remains).
- How test-era rows for a reused `node_id` are separated from campaign data
  (rename/archive by explicit owner decision, a campaign/device identifier, or
  a firmware-side boot counter that never regresses). Historical rows must not
  be deleted or rewritten silently.

## 53.7 Remediation applied — 2026-10-01 (project-owner decision)

The project owner decided to remove all previous `node-002` data from the live
database so the new physical NODE_02 starts with an empty identity space.

1. Full verified backup before any change:
   `E_NOSE_BACKUPS/enose-20261001T195026Z.dump` (outside the repository).
2. In one transaction with `nodes`, `measurements`, `message_instances`, and
   `events` locked, every `node-002` row was exported to CSV
   (`E_NOSE_BACKUPS/node-002-export-20261001/`, with `SHA256SUMS` and
   `README.md`) and then deleted: 121 measurements, 166 message instances,
   86 events, 1 node projection. Exported counts equal deleted counts.
3. The export includes the boot-1 rows of the new device received during the
   incident; they are preserved there, not in the live database.

This removes the stale `boot=77` projection and the test-era identity
collisions for `node-002` only. **The code defect in 53.3 remains open**: any
node whose `boot_counter` restarts (re-flash, NVS erase, device replacement)
will reproduce the flapping until the projection/liveness guard is corrected.
The Telegram token logging issue in 53.5 also remains open.

# 54. Container Image and Azure Deployment Hardening

Date of implementation update: **2026-10-03**.

This section is additive. It records the deployment audit, the code changes
made to run the server as a container on Azure, and the remaining gates. The
operator guide is `docs/deployment/AZURE.md`; the platform decision is
`docs/architecture/decisions/ADR-001-azure-deployment-platform.md`. The JSON
contract, persistence model, identity, duplicate/gap/out-of-order logic,
MQTT QoS and event taxonomy are **unchanged**.

## 54.1 Deployment decision (summary of ADR-001)

```text
Azure Container Apps (Consumption, min=max=1 replica, 0.25 vCPU / 0.5 GiB)
    one uvicorn process, one worker
Azure Database for PostgreSQL Flexible Server B1MS, 64 GB, sslmode=verify-full
Container image from ./Dockerfile (linux/amd64), pinned by constraints.txt
Config = Container Apps env vars; secrets = Container Apps secrets (secretref:)
Temporary private access = ingress IP allow-list (auth decision §30.19 OPEN)
```

The server **must run as exactly one process, one worker and one replica**.
The MQTT subscriber, the WebSocket `ConnectionManager` and the node-silence
monitor live in process memory. Several workers or replicas would create
competing MQTT subscribers (false `duplicated` receptions in
`message_instances`, competing events) or, with a shared client ID, a HiveMQ
session takeover loop. Scale-to-zero would stop ingestion. Do not change
`--workers 1` or the replica limits without revisiting this section.

## 54.2 New files

- `Dockerfile`: `python:3.14-slim`, non-editable install with
  `--constraint constraints.txt`, non-root user `enose` (uid 10001),
  `PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt` (the system bundle
  contains DigiCert Global Root G2 and Microsoft RSA Root CA 2017, used by
  Azure PostgreSQL), exec-form `CMD` running
  `uvicorn enose_server.main:app --host 0.0.0.0 --port 8000 --workers 1
  --proxy-headers --forwarded-allow-ips * --timeout-graceful-shutdown 20`.
  The `CMD` deliberately bypasses the §52 zsh terminal logger, which assumes
  macOS paths and `.venv`; in the container, stdout is the log stream.
- `.dockerignore`: excludes `.env*`, keys/certs, `.venv`, `.git`, tests,
  scripts, docs, dumps, logs and checkpoints. Only `pyproject.toml`,
  `constraints.txt` and `src/` reach the image.
- `constraints.txt`: runtime dependency versions validated by the test
  suite. Without it, the image resolved FastAPI 0.142.2/uvicorn 0.54.0
  instead of the tested 0.141.1/0.52.1. Regenerate deliberately and rerun
  the suite.
- `tests/test_deployment_hardening.py`: 21 regression tests for this section.
- `docs/deployment/AZURE.md`, `docs/architecture/decisions/ADR-001-...`.

## 54.3 Code changes and why

### `pyproject.toml`

Added `[build-system]`, `[tool.setuptools.packages.find] where=["src"]` and
`package-data` for `frontend/*.html` and `frontend/*.geojson`. A built wheel
previously **omitted the frontend** (verified by listing the wheel), so a
non-editable install would have served no UI.

### `hivemq_api/client.py`

- `connect()` → `connect_async()` before `loop_start()`. The Paho thread
  retries the first connection and later reconnections (1–120 s backoff).
  FastAPI now starts even when HiveMQ is unreachable. Missing MQTT
  credentials still fail fast.
- `_on_connect` no longer subscribes on a rejected CONNACK (`is_failure`); it
  logs the rejection.
- New `status()` with connection state, last connect/disconnect times and
  reason, disconnect count, `messages_received`, `invalid_messages`,
  `processing_failures`, `last_message_received_at` and
  `seconds_since_last_message`. These are server-side diagnostics, not
  telemetry, and are never written into payloads.
- Topic, QoS (0), clean session, keepalive and payload handling are
  unchanged.

### `config.py`

- `APP_ENV=production` with `MQTT_ENABLED=true` rejects the default
  `MQTT_CLIENT_ID=enose-server-local`: two servers sharing a client ID expel
  each other from HiveMQ in a loop.
- `APP_ENV=production` with a non-local database host requires
  `sslmode=verify-full` or `verify-ca` (in `DATABASE_URL` or `PGSSLMODE`).
  This follows Microsoft's TLS guidance for Azure PostgreSQL.
- New `DATABASE_COMMAND_TIMEOUT_SECONDS` (default 30), passed to the asyncpg
  pool as `command_timeout`, so a hung connection cannot block ingestion
  indefinitely.
- New `load_settings()`. Pydantic validation errors echo `input_value`,
  which could include `DATABASE_URL`, `MQTT_PASSWORD` or the Telegram token.
  The loader re-raises a `RuntimeError` built only from field locations and
  messages (`include_input=False`, `from None`).

### `repository/postgres.py`

The constructor accepts optional `command_timeout` and forwards it to
`asyncpg.create_pool()`. No SQL, schema, migration or transaction change.

### `main.py`

- `httpx`/`httpcore` loggers set to WARNING. **This closes the code part of
  §53.5**: Telegram request URLs, which contain the bot token, are no longer
  logged. The token must still be rotated, because earlier `.log` and
  `.timelapse.tsv` files contain it.
- `monitor_node_silence()` catches exceptions per iteration, logs them and
  continues. It records `last_success_at` and `consecutive_failures` in
  `silence_monitor_state`. Previously one database error killed the task
  silently for the rest of the run while `/api/health` stayed 200.
- Telegram tasks are kept in `_background_tasks` until done, so they cannot
  be garbage-collected mid-send. Delivery stays fire-and-forget (§21, §47.5).
- New `runtime_status()` with `ingestion` (`receiving` | `stale` |
  `disconnected` | `disabled`), the MQTT status and the silence-monitor
  state. `stale` means connected but no message for more than
  `NODE_SILENCE_TIMEOUT_SECONDS`.
- Startup/shutdown log lines: `startup complete`, `shutdown started`,
  `shutdown complete`.

### `api/routes.py`

`build_router()` accepts an optional `runtime_status` callable (backward
compatible). `/api/health` keeps `status` and `mode`, keeps HTTP 503
`Persistence unavailable` on database failure, and merges the runtime status
into the body. **MQTT state never changes the HTTP status**, so a platform
liveness probe cannot restart the server because nodes or the broker are
silent. This distinguishes "server dead" (no response), "database down"
(503) and "alive but not receiving MQTT" (200 with `ingestion` other than
`receiving`).

### `.env.example`

Documents `DATABASE_COMMAND_TIMEOUT_SECONDS`, the `verify-full` URL form and
the requirement for a unique client ID per environment. No secrets.

## 54.4 Findings that remain open (not changed by this section)

- **HiveMQ capacity:** the free Serverless plan advertises 10 GB/month. The
  experiment publishes ≈ 11 GB/month (4.2 KB × 1 msg/s), plus delivery to
  each subscriber. Verify the actual plan before the campaign. A broker change
  requires a documented comparison (§6.3).
- **Storage:** measured ≈ 3.05 KB/row in `measurements` and ≈ 3.11 KB/row in
  `message_instances` (local DB, 2026-10-03), ≈ 35–38 GB for 61 days. That
  exceeds the 32 GB student allowance, so provision 64 GB. Storing the payload
  once is part of the open decision §15 and was not changed.
- **QoS 0 + clean session:** publications during a restart or redeployment
  are lost and appear as `SAMPLE_SEQUENCE_GAP`. Changing QoS/session requires
  separate analysis (§48 interaction).
- **Redeploy overlap:** single-revision updates briefly run two revisions
  with the same client ID. Redeploy deliberately and record the time.
- **Access control:** §30.19 remains open. Do not expose the ingress without
  an IP allow-list or platform authentication.
- **§53 `boot_counter` projection defect** remains open and is a
  required-before-production item.
- **Restore drill** (§51.5) remains open.
- **Tests and the local `.env`:** `test_health` starts the real app, which
  connects to HiveMQ/PostgreSQL configured in the local `.env` with the local
  client ID. Recommended: isolate test settings.
- MQTT disconnections are logged and counted but not yet persisted as
  `events` (§33); this is recommended.

## 54.5 Validation evidence

- Local suite: **52 passed, 1 skipped** (31 existing + 21 new).
- Real PostgreSQL integration (`RUN_POSTGRES_INTEGRATION=1`): **1 passed**.
- Suite inside the `linux/amd64` image against the installed package:
  **45 passed** (backup-script and integration modules excluded; they are not
  part of the image). After §54.6 hardening: **46 passed** (pytest mounted
  from outside because the image no longer ships pip).
- Image: runs as `enose` uid 10001; no `.env` and no secrets in layers or
  `docker history`; frontend present; Azure root CAs present; ≈ 64 MB compressed (≈ 267 MB unpacked);
  versions match `constraints.txt`.
- Container + local PostgreSQL: health 200 `postgresql`; frontend pages,
  geojson, `/api/nodes`, `/api/events` 200; silence monitor running;
  WebSocket `OPEN`; `docker stop` → exit 0 with ordered shutdown in < 1 s.
- Failure behavior: unreachable DB at startup → exit 3 with
  `Application startup failed`. Production guards reject in-memory mode, the
  default client ID and `sslmode=require`. A configuration error with a secret
  in the environment does not print the secret.
- Real HiveMQ from the container: TLS CONNACK Success, SUBACK QoS 0, and
  `ingestion: stale` with no active nodes. End-to-end on an isolated topic
  (`enose-validation/+/telemetry`, non-retained, in-memory repository, no
  writes to the campaign database): publish → `[MQTT_RX]` → WebSocket payload;
  malformed JSON → `invalid_messages: 1`; health `receiving`.
- Temporary env files used for container tests were created with mode 0600
  in a scratch directory and deleted afterwards.

## 54.6 Image vulnerability triage and hardening

Date: **2026-10-03**.

Docker Desktop (Docker Scout) reported 38 vulnerabilities on the first image:
0 critical, 8 high, 4 medium, 26 low. **All came from the `python:3.14-slim`
base layer; the server's own layer had none.** Trivy was used as an
independent scanner (it counts per affected package, so its totals are
higher with the same unique CVEs).

Findings and decisions:

- The 6 Python findings (urllib3 2.7.0, msgpack 1.1.2, setuptools 70.3.0)
  were **pip's vendored libraries** (`pip/_vendor`, plus pip's wheel in
  `ensurepip/_bundled`). The server never imports them. The Dockerfile now
  uninstalls pip and removes `ensurepip/_bundled` after installing the
  package, leaving 0 Python findings.
- One Debian finding had a published fix (`libpcre2-8-0`, CVE-2026-103111).
  The Dockerfile now runs `apt-get upgrade` during the build.
- All setuid/setgid bits are removed (`mount`, `umount`, `su`, `passwd`, …),
  leaving 0 privileged binaries. Two remaining util-linux CVEs depend on SUID
  `mount`.
- Remaining: 8 unique high Debian CVEs with no published fix (`affected` /
  `fix_deferred`) in util-linux, libacl, ncurses, systemd-homed and Perl
  Archive::Tar. Exposure assessment: none is reachable from the server's
  inputs (HTTP, WebSocket, outbound MQTT). Each requires local execution of
  administration tools the process never invokes. The process runs as uid
  10001 with no SUID binaries. These findings remain visible in scanners
  until Debian ships fixes; this is expected.
- Result: 0 critical, 0 Python, **0 findings with an available fix left
  unapplied**.

Operational rule: rebuild with `docker build --pull` and rescan before the
campaign and at least monthly during it, and record each deployed tag and
digest. Do not reintroduce pip or SUID binaries into the runtime image. A
minimal/hardened base image is optional and would change the validated
runtime.

Validation after hardening: Trivy rescan as above; 0 SUID/SGID files;
in-image suite 46 passed; container health 200, frontend 200, Docker
HEALTHCHECK `healthy`, `docker stop` exit 0 with ordered shutdown; host suite
unchanged (52 passed, 1 skipped).

## 54.7 Container Apps environment mode (2026-10-03)

The Container Apps environment **must be a standard WorkloadProfiles
environment**, created with an explicit `--environment-mode WorkloadProfiles`.
It must **not** be an Express environment. With the preview `containerapp`
CLI extension (1.3.0b5), `az containerapp env create` without the flag created
an Express environment.

Microsoft's Express documentation describes request-driven compute that scales
down when HTTP traffic stops, and lists MQTT consumers and long-running
workloads as out of scope. This server keeps a persistent MQTT subscription
and a silence monitor that must run with no HTTP traffic, so Express would
silently stop ingestion.

Express also rejects system-assigned registry identities. Separately, the CLI
cannot auto-assign `AcrPull` for a registry whose login server carries a
domain name label (`<name>-<suffix>.azurecr.io`). Image pulls therefore use a
**user-assigned managed identity** (`enose-pull-id`) granted `AcrPull` on the
registry.

Watch for Microsoft's automatic Express migration notices. The FAQ states that
eligible environments may be migrated with 25–30 days' notice unless the owner
opts out. MQTT consumers are stated to be out of scope, but any notice for this
environment must be opted out.

## 54.8 Production deployment status (2026-10-04)

The server is **deployed and ingesting in Azure**. Resource names and the
image digest are recorded in `docs/deployment/DEPLOYMENT_LOG.md`, which must be
updated on every redeploy, restart or pause so operational reception gaps can
be told apart from node failures.

```text
Region            canadacentral (subscription policy allows only chilecentral,
                  canadacentral, northcentralus, westus2, mexicocentral)
Resource group    ENOSE_SERVER_PROJECT
Registry          enosebase (Basic; login server with domain name label)
Image             enose-server:1.0.0  sha256:be1eae12…d8853
Environment       enose-cae (WorkloadProfiles / Consumption — never Express)
App               enose-server, 1/1 replica, 0.25 vCPU / 0.5 GiB,
                  MQTT_CLIENT_ID=enose-server-azure, ingress IP allow-list
Pull identity     enose-pull-id (user-assigned, AcrPull)
Database          enose-pg-15785, PostgreSQL 17, B1MS, 64 GB, verify-full TLS,
                  app role enose_app (owns DB and schema public),
                  read-only role enose_reader for visual inspection
```

Verified on 2026-10-04 06:55Z, ~8.8 h after first start:

- 5115 MQTT messages received;
- 0 invalid messages, 0 persistence failures, 0 MQTT disconnects;
- `ingestion: receiving`, and all five nodes present in `/api/nodes`.

Azure-specific findings recorded during deployment:

- On Azure PostgreSQL, schema `public` of a new database is owned by
  `azure_pg_admin`. The application role needs
  `ALTER SCHEMA public OWNER TO enose_app`, or startup fails with
  `permission denied for schema public`.
- `az ... create` prints generated admin passwords unless `-o none` is used.
- The CLI cannot auto-assign `AcrPull` for registries with a domain name label;
  the guide uses a user-assigned identity instead.

Operating rules:

- The PostgreSQL database in Azure is the campaign source of truth.
- Never run a local server with `MQTT_CLIENT_ID=enose-server-azure`.
- Keep `MQTT_ENABLED=false` and `TELEGRAM_ENABLED=false` locally unless a
  deliberate parallel test is intended.
- Do not stop the server during the campaign.
- Inspect data with `enose_reader`, never with `enose_app` or the admin role.

Open before the campaign:

- health probes;
- restart and database-recovery drills;
- restore drill (§51.5);
- external health monitor and budget alert;
- HiveMQ plan versus traffic (§54.4);
- the §53 `boot_counter` defect;
- the authentication decision (§30.19);
- the origin of occasional LIVE `DUPLICATED` receptions (deduplication is
  working; possible firmware resend).

## 54.9 Analysis-phase handoff (2026-10-04)

`docs/analysis/HANDOFF_FASE_ANALISIS.md` summarizes, for the mathematical and computational analysis phase:

- the data model and the exact payload structure (with a real redacted example);
- the verified physical relations in the data (`voltage_v = raw x lsb_v`, `rs_ohms = RL (Vref - Vout)/Vout`, ratiometric `vref_v` from ADS1115 A0);
- the quality semantics (null, gaps, duplicates, missing device time, boot resets);
- volume figures, read-only extraction queries, and the metrological rules for derived data.

The current gas sensors in the payload are **MQ3 (A1), MQ135 (A2) and MQ9 (A3)**. Earlier mentions of "MQ31/MQ32" in §40 are outdated labels.

## 54.10 Operational findings after the first production days (2026-10-15)

Source: Log Analytics (`ContainerAppConsoleLogs_CL`), `/api/health` and
`az containerapp revision list`. Details are in
`docs/deployment/DEPLOYMENT_LOG.md`.

**1. Azure replaces replicas without a deployment, and the overlap breaks
MQTT.** On 2026-10-05 07:13Z the platform started a new replica of the same
revision while the old one was still running. Both used
`MQTT_CLIENT_ID=enose-server-azure`, so they expelled each other from HiveMQ:
77 connects and 77 disconnects in ~100 s, with only 2 messages received.
QoS 0 publications in that window were lost. It happened again on
2026-10-07 22:21Z with a ~3 s overlap.

The §54.4 "redeploy overlap" risk therefore also applies to platform-initiated
replica moves and maintenance, which the operator neither schedules nor sees.

Candidate mitigation, **not implemented, owner decision required**: derive a
per-replica client ID, for example `enose-server-azure-<hostname>`. During an
overlap both replicas would then receive and persist. `measurements` stays
unique through the identity constraint, but `message_instances` would record
the second reception as `duplicated` and node events could be emitted twice.
The trade-off is a few seconds of audit noise instead of data loss. The
production guard against the shared default ID must remain.

**2. All five nodes stopped publishing simultaneously** (later confirmed by the
operator: the nodes were switched off on purpose for repairs, which closed the
first ~2-day trial campaign) at
2026-10-07 03:36:39Z. The server stayed connected and subscribed (SUBACK
reconfirmed on 2026-10-07 22:21Z), and `ingestion: stale` correctly reported
"alive but not receiving". A simultaneous stop of all nodes points to a common
upstream cause: site power or WiFi, nodes switched off, or broker-side
limits. This must be checked on the nodes and in the HiveMQ console. It is not
a server fault.

**3. A PostgreSQL outage was survived.** On 2026-10-12 06:41–06:43Z the
database refused connections for ~2 min, probably Azure maintenance. The
supervised silence monitor logged 9 consecutive failures and recovered
without intervention. This is the first real-world validation of §54.3.

**Monitoring gap confirmed.** Nobody noticed findings 1–2 for ~8 days. The
external `/api/health` monitor with an alert on `ingestion != receiving`
(§54.8, open) is therefore required before the campaign, not optional.

## 54.11 §53 corrected in code; resilience test plan (2026-10-15)

**§53 (boot_counter regression → event flapping) is corrected** in
`PostgresTelemetryRepository.save()`, by the owner's decision to separate the
two quantities. It ships in image `enose-server:1.1.0`.

- `nodes.last_seen_at` is liveness. It now follows every persisted reception:
  `GREATEST(nodes.last_seen_at, EXCLUDED.last_seen_at)`, including backlog,
  out-of-order and duplicate receptions. A node whose `boot_counter` regresses
  is therefore no longer declared silent every cycle.
- The projected `last_payload`, `last_boot_counter` and `last_sample_sequence`
  advance:
  - within the same boot when `sample_sequence` is greater than or equal
    (unchanged);
  - across boots only for a new observation (`accepted` or `sequence_gap`)
    that is `LIVE` **or** has a higher boot.

  `boot_counter` is never assumed to be monotonic. A late message from an
  older boot is `out_of_order` and cannot revert the projection. A normal
  reboot (higher boot) keeps the previous behavior, even when its first sample
  is `BACKLOG`.
- Measurement identity, deduplication, gap and out-of-order classification,
  events and the schema are unchanged.
- Residual edge, accepted: a new, previously unseen `LIVE` sample of an older
  boot that arrives after a reboot would briefly move the projection back.
  This requires reordering across a reboot of a single publisher.

Evidence:

- New integration test
  `test_postgres_boot_counter_regression_keeps_liveness_and_projection`
  against real PostgreSQL. It reproduces 77→1 regression, new-boot backlog,
  new-boot LIVE, a late old-boot LIVE, in-boot reordering, genuine silence
  (exactly one `NODE_DISCONNECTED`) and a normal reboot.
- **Negative control:** the same test fails against the previous UPSERT
  (`last_seen_at` stuck 30 days in the past).
- Local suite with integration: 54 passed. In-image suite for 1.1.0: 46
  passed. 0 SUID files, no pip, 0 vulnerabilities with an available fix.

Owner decisions on 2026-10-15:

- **Per-node concurrency: risk accepted.** Firmware backlog is limited to 4 Hz
  theoretical (0.4 Hz observed). A `pg_advisory_xact_lock` per `node_id` is the
  documented fix if resilience tests show unexplained gap or out-of-order
  classifications.
- **Per-replica client ID:** pending decision (§54.10).

The resilience and backlog-recovery test plan, with acceptance criteria and
verification SQL, is in `docs/testing/PLAN_PRUEBAS_RESILIENCIA.md`.

## 54.12 IMPORTANT CHANGE — MQTT client ID per replica (2026-10-15)

Decision record: `docs/architecture/decisions/ADR-002-mqtt-client-identity-per-replica.md`.
Ships in image `enose-server:1.2.0`. Owner decision (option A of §54.10).

**What changed.**

- New setting `MQTT_CLIENT_ID_PER_REPLICA` (default `false`). When `true`, the
  broker sees `MQTT_CLIENT_ID-<replica hostname>` (sanitized; SHA-256 digest
  when longer than 100 characters).
- Production on Azure Container Apps must set `MQTT_CLIENT_ID_PER_REPLICA=true`.
- Every reception records its receiver in `message_instances.details.receiver`.
  This is server metadata, never written into the payload, and needs no schema
  change.
- `/api/health` exposes `mqtt.client_id`.

**Why.** Hosted platforms overlap old and new copies during replacements. With
a fixed ID, the copies expel each other from the broker and QoS 0 telemetry is
lost. On 2026-10-05 this cost ~100 s of data: 77 takeovers, 2 messages
received. With distinct IDs both copies receive. `measurements` stays unique
through the identity constraint, and the second reception is a flagged
`duplicated` row that carries a different receiver.

**Rule by hosting platform** (full table in ADR-002):

- If the platform can run two copies at once, even briefly, use per-replica
  IDs. This covers Container Apps, App Service, and Kubernetes rolling
  updates.
- Stop-before-start hosts may keep a fixed ID: single VM, `docker run`, ACI,
  Kubernetes `Recreate`.

**Unchanged.**

- The single-replica rule (min = max = 1). Per-replica IDs mitigate transient
  overlaps only.
- The guard rejecting the default base ID in production.
- QoS, topic, identity, deduplication, classification, events and schema.

**Analysis impact.** Two `message_instances` rows with the same identity,
different `details.receiver` and near-identical `server_received_at` are a
replica-overlap duplicate. The same receiver twice suggests a firmware resend.

**Evidence.**

- Unit tests for ID resolution (fixed versus per-replica, stability,
  sanitization, bounding, hostname default, guard, receiver propagation).
- Integration test with two repositories saving 20 publications concurrently
  against real PostgreSQL: 20 measurements, every repeat `duplicated`, both
  receivers recorded.
- A separate measurement of the same run: 20 internal `DUPLICATE_MESSAGE`
  events and a single `NODE_LIVE`.
- Local suite: 58 passed (3 integration tests skipped without
  `RUN_POSTGRES_INTEGRATION`). With integration: 3 of 3 passed.

Image 1.1.0 (the §53 fix only) was built but never deployed; 1.2.0 contains
both changes.

Deployment of 1.2.0 (2026-10-15 06:04Z, revision `enose-server--0000001`,
digest `sha256:baa9fbe5…4a9e235`) is verified in Log Analytics:

- the new replica connected once with its per-replica client ID and was never
  disconnected;
- the old replica's only disconnect was its own shutdown.

This is the first real validation of ADR-002 (contrast: 77 takeovers on
2026-10-05).


# 55. Resilience Validation for the INFONOR 2026 Article and `persisted_at`

Date: **2026-10-15**. Context: the article "Arquitectura IoT de bajo costo con
integridad y trazabilidad de datos para campañas científicas longitudinales"
was accepted at INFONOR 2026; the final version is due **2026-10-19**. The
reviewers asked for multinode recovery, backend-down and power-cut evidence,
identity-based completeness and latency up to PostgreSQL. The original
single-node validation used two log harnesses and a local backend; the
multinode validation uses PostgreSQL in Azure as its only data source, plus
the serial harness on one node.

The article is kept as `docs/JuanDavidVegaJurado.pdf` and converted to
`docs/paper/INFONOR2026_articulo.md`. Tables 1–4 and equations (1)–(7) were
rebuilt by hand; the PDF remains the reference. Table 4 (single node) is not
recalculated by this work.

## 55.1 `measurements.persisted_at` (owner-approved schema change)

Migration 2 in `src/enose_server/repository/postgres.py`:

```sql
ALTER TABLE measurements ADD COLUMN IF NOT EXISTS persisted_at TIMESTAMPTZ;
ALTER TABLE measurements ALTER COLUMN persisted_at SET DEFAULT clock_timestamp();
```

- **Two steps on purpose.** `ADD COLUMN ... DEFAULT clock_timestamp()` in one
  statement uses a volatile default. That rewrites the whole table under an
  exclusive lock, which blocks ingestion. It would also stamp every
  historical row with the migration time, which is fabricated data. In two
  steps, existing rows stay `NULL` (reported as NA) and only new inserts get
  a value.
- **What it measures.** `server_received_at` is set when `TelemetryMessage`
  is built inside the MQTT callback. `persisted_at − server_received_at`
  therefore covers Pydantic validation, the hand-off to the event loop and
  the transaction up to the `INSERT`, not the commit. `duplicated` receptions
  insert no row and have no `persisted_at`.
- **No other change.** The `INSERT` does not name the column, so ingestion
  code, identity, classification and events are unchanged.
- **Azure rollout.** To avoid a redeploy and its reception gap, the operator
  applies the two statements manually as `enose_app` with
  `SET lock_timeout = '3s'`. The operator does **not** insert a
  `schema_migrations` row. The next image applies migration 2 idempotently
  and records it.
- **Applied in Azure** by the operator between 2026-10-15 22:15Z and 2026-10-16T05:37Z, with no redeploy. The column and its `clock_timestamp()` default were verified read-only; T1 rows are `NULL` (NA). See `DEPLOYMENT_LOG.md`.
- **Local database.** The local single-node database is not migrated
  automatically. It changes only when a local server with
  `DATABASE_ENABLED=true` starts.
- **Tests.** The integration test checks migration version 2 and
  `persisted_at >= server_received_at`. It needs `RUN_POSTGRES_INTEGRATION=1`
  and has not yet run against this change: the local role cannot create a
  disposable database, and the historical local database was deliberately
  left untouched.

## 55.2 Test plan

`docs/testing/PLAN_PRUEBAS_RESILIENCIA.md` defines the owner-confirmed tests:

| Test | Action | Runs | Drop priority |
|---|---|---|---|
| T1 | 60-min multinode LIVE baseline | 1 | 4 |
| T2 | One node blocked on the hotspot for 5 min | 3 | 5 (dropped first) |
| T3 | All 5 nodes lose Wi-Fi for 5 min | 3 | 1 |
| T4 | Power cut during offline accumulation, on the harness node | 1 | 3 |
| T5 | Backend stopped for 5 min with the broker active | 1 | 2 (executed last) |

**Known T4 weakness, to be stated in the article.** Samples in RAM at a power
cut are the last of the previous boot. No later sequence exists in that boot,
so the backend raises no `SEQUENCE_GAP`: the tail loss is invisible to the
detection mechanism. Those samples were never transmitted, so they do not
appear as duplicates either. The loss is measured exactly with the harness and
cross-checked from the database with the logbook `POWER_OFF` time.

## 55.3 Logbook

`results/resilience/` is excluded from Git; it contains identifiers and
payload hashes.

- `runs.csv` columns: `run_id, prueba, configuracion, condicion, nodos,
  nodo_harness, harness_dir, notas`.
- `marcas.csv` columns: `run_id, marca, utc, nodo, nota`.
- Marks: `INICIO`, `WIFI_OFF`, `WIFI_ON`, `POWER_OFF`, `POWER_ON`,
  `BACKEND_STOP`, `BACKEND_START`, `FIN`.

The logbook is the only source of experiment windows. Test type `OBS` marks
observational windows from real incidents, which are not designed
experiments.

## 55.4 Analysis tool `scripts/resilience/`

The tool uses only the standard library and is not part of the server image.

```bash
python -m scripts.resilience comprobar
python -m scripts.resilience analizar T3-01 T3-02 | --todas [--dir results/resilience]
python -m scripts.resilience resumen
```

**Connection.** The tool runs `psql` with the libpq service
`ENOSE_PG_SERVICE` (default `enose_azure`). The password lives in
`~/.pgpass` (mode 0600, filled in by the operator), and the tool never reads
or prints it. Every session runs with `PGOPTIONS`:

- `default_transaction_read_only=on`;
- `statement_timeout=60s`;
- `TimeZone=UTC`.

Before any query, `SHOW transaction_read_only` must return `on`.
`PGPASSWORD` is never forwarded.

**Modules:**

- `queries.py`: SQL, stored verbatim in `metrics.json`;
- `db.py`: the `psql` runner;
- `bitacora.py`: logbook reading and validation;
- `metrics.py`: pure functions over query rows;
- `harness.py`: node-side source;
- `analyze.py`: per-run orchestration;
- `summary.py`: aggregation.

**Per-run output** in `results/resilience/<run_id>/`:

- `raw/*.csv`: exact `psql` output; payloads as md5 unless
  `--payload-completo`;
- `metrics.json`: per-node metrics, run totals, NA reasons, the analysis
  window and every SQL statement with its variables.

**Metric definitions:**

- **Completeness by identity.** For each `(node_id, boot_counter)`, the
  expected range runs from the first to the last `sample_sequence` received in
  the window (`server_received_at`). Present observations are canonical
  `measurements` rows in that range, counted without a time filter, so late
  backlog counts. The tool reports missing ranges, and "sin pérdida" only when
  missing = 0. Tail losses before a reboot are outside this range (§55.2).
- **Single recovery measure.** Unique recovered observations are canonical
  `measurements` rows with `delivery = BACKLOG`. They are cross-checked
  against `message_instances` BACKLOG rows that are not `duplicated`.
  Receptions, duplicates and transmission attempts are reported separately.
- **Drain.** Drain time is the last minus the first BACKLOG reception at the
  server, counting only receptions at or after the run's recovery mark
  (`WIFI_ON`, `POWER_ON` or `BACKEND_START`). A start-up backlog therefore
  does not inflate it. Recovery rate is unique observations divided by drain time.
  `f_rx_backlog` is (N − 1) divided by drain time. If no LIVE reception follows
  the last BACKLOG reception, drain metrics are NA.
- **Duplication.** The tool reports the BACKLOG duplication rate and the
  article's equation (6) over the whole window.
- **Latency.** LIVE latency is `server_received_at − device_timestamp`, using
  only samples with `ntp_synced`; it includes NTP clock error. The server-to-
  database segment is `persisted_at − server_received_at`. LIVE end-to-end
  latency is `persisted_at − device_timestamp`.
- **Silences and reconnection delay.** The longest gap between receptions,
  and the time from `WIFI_ON`, `POWER_ON` or `BACKEND_START` to the first
  reception after it.
- **Boots and storage.** Boots seen in the window and their `reset_reason`.
  Maximum `storage_pending_samples` and storage states.
- **Events.** Event counts and LIVE→DISCONNECTED alternations within 60 s
  (§53 check).
- **T4 tail loss.** `cola_perdida_exacta` is the last sequence the harness saw
  acquired minus the last persisted sequence. `cola_perdida_reconstruida`
  divides `POWER_OFF` minus the last persisted sample time by the sampling
  period. The sample time is its `device_timestamp`, or its `uptime_ms`
  anchored to a timestamped sample of the same boot. It is labelled as a
  reconstruction, ±1 sample. Nothing is written back to the data.
  `cola_perdida_por_referencias` uses the other nodes as a clock. Each
  reference's `sample_sequence` at `POWER_OFF` (device time) is corrected by
  its sequence offset, measured at the cut node's last LIVE sample before
  `WIFI_OFF`. The tail loss is the median of those estimates minus the cut
  node's last persisted sequence. A reference counts only if it has a
  persisted sample within one sampling period before `POWER_OFF`, which
  excludes references that lost their own tail. On T3-03 both methods give
  10, 10, 0, 0 and 0, with zero spread between references.
- **Node side**, labelled `lado_nodo`, uses the harness `events.csv` with the
  same definitions as equations (2)–(4) of the article: PUBACK latency paired
  by `packet_id`, `f_BACKLOG = (N − 1)/(t_N − t_1)` and `τ = N/(t_N − t_1)`.
  These run on the host clock.

**`summary.csv` columns:** `configuracion, prueba, condicion, metrica,
unidad, nivel, n, media, de, min, max, valores, na`. The levels are:

- `corrida`: totals over the run's nodes;
- `nodo`: nodes the action targeted;
- `nodo_no_afectado`: nodes that kept running;
- `lado_nodo`: harness values.

SD is the sample SD (n − 1) and is NA when n < 2. `summary.md` has one table
per configuration; `azure` and `local` are never mixed.

## 55.5 Validation

- `tests/test_resilience_analysis.py`, 9 tests:
  - logbook validation;
  - password isolation and the read-only session options;
  - psql timestamp parsing;
  - drain completeness rule and rates;
  - NA when `persisted_at` does not exist;
  - exact and reconstructed T4 tail loss;
  - flapping counter;
  - harness PUBACK pairing;
  - an end-to-end run with a fake reader through `metrics.json` and
    `summary.csv`.
- Full local suite: **67 passed, 3 skipped**.
- A validation logbook with three real Azure windows is in
  `results/validacion_azure/`: the 2026-10-04 LIVE hour, the 2026-10-05
  replica overlap and the 2026-10-15 backlog check. The real-database run is
  pending until `~/.pgpass` is completed.

## 55.6 Temporary removal of the ingress IP allow-list (2026-10-15)

**Owner decision:** on 2026-10-15 at ~19:16Z the Container Apps ingress rule
`operator` (IP allow-list) was removed **temporarily**, so the monitor could be
reached from a new location.

- **Current exposure.** Until the rule is restored, the frontend, REST API,
  WebSocket and payload endpoints are **public with no authentication**. This
  knowingly deviates from §23 (private monitoring page) and leaves §30.19
  open.
- **Not affected.** MQTT ingestion, the persistence path and PostgreSQL. The
  database firewall still only allows the operator's previous IP, plus Azure
  services.
- **Restore.** The removed rule is backed up outside the repository in
  `~/.enose/ingress-allowlist-backup-20261015.json` (mode 0600). Restore it
  with `az containerapp ingress access-restriction set` for each IP that must
  be allowed.
- **Logbook.** Record the restore time in `docs/deployment/DEPLOYMENT_LOG.md`.


## 55.6 T1 results (2026-10-15 session) and an acquisition finding

There was no live logbook for T1. The windows were therefore taken from the
data and confirmed by the operator:

- **T1-02, the whole continuous session:** 18:53Z–22:15:30Z.
- **T1-01, one hour selected afterwards by a declared criterion:** among the
  60-min windows with all 5 nodes active every minute, the one with the fewest
  BACKLOG receptions, ties broken by fewest duplicates. Result: 19:19Z–20:19Z.
  No hour without BACKLOG exists. The link is a phone hotspot connected to
  another router.

Results from PostgreSQL, read-only; `persisted_at` did not exist yet:

- **T1-02:**
  - 12 125/12 125 observations present by identity; 0 `sequence_gap`,
    0 `out_of_order`, one boot per node;
  - 1 244 `duplicated` receptions, all but 6 on LIVE messages;
  - 42 unique observations recovered by BACKLOG, 12 of them without device
    time. The BACKLOG came from spontaneous micro-cuts; at 19:12Z and 20:29Z
    they hit all 5 nodes at once, while the server reported no MQTT
    disconnection;
  - no LIVE/DISCONNECTED flapping.
- **T1-01:**
  - 3 599/3 599 present; 211 duplicates (D from equation 6 is 4.1–9.8 % per
    node); 1 BACKLOG reception;
  - LIVE device→server latency: mean 1.61–1.76 s and p95 1.86–2.09 s per
    node. This includes NTP clock error and the time between acquisition and
    publication.

**Acquisition finding (firmware/hardware, not the server).** The ADS1115
channels A0–A3 of node-002 (19:11:08Z, sequence 215) and of node-004
(19:53:22Z, sequence 721) were reported disconnected and never recovered.
2 210 of 2 425 node-002 samples and 1 704 of 2 425 node-004 samples have null
MQ voltages. This matches the known I2C lock (§44.9, §45.5), which needs a
physical restart. In the same session:

- node-004 BME280/BMP280 flapped about 45 times;
- node-005 DS18B20 (MQ135, MQ3) flapped 23–38 times.

The observations themselves are complete; the missing chemical values are
preserved as null. This must be resolved before the two-month campaign.

The owner will replace the faulty ADS1115, BME280/BMP280 and DS18B20 parts before the campaign. These faults are out of scope for T1–T5: those tests measure transport, persistence and identity integrity, and no T1–T5 metric uses sensor values.

## 55.7 T3-01 (2026-10-16) and the flash finding on nodes 2–5

Full results are in `docs/testing/RESULTADOS_PRUEBAS_RESILIENCIA.md` §6.

- **node-001:** 0 missing; 99 unique observations recovered in 173.9 s,
  0.57 samples/s, consistent with Table 4.
- **node-002 to node-005:** exactly 48 missing each (sequences 51–98, three
  16-sample batches). All their payloads since 2026-10-03 report
  `storage_flash_free_bytes = 0` and `storage_flash_used_bytes = 0`, so they
  have no usable LittleFS. The batches that should have gone to flash were not
  kept; only the RAM batch survived.
- **Server behaviour was correct:** one `SAMPLE_SEQUENCE_GAP` per node with
  the exact range, and nothing fabricated.
- **First `persisted_at` data:** server→PostgreSQL mean 10–16 ms, p95
  13–19 ms per node.
- **`storage_state` is not reliable:** node-001 reports `STORAGE_ERROR` while
  its flash works.

This is a firmware or partition issue to fix on nodes 2–5 before the
remaining T3 runs.

**T3-02 (2026-10-16, flash fixed on nodes 2–5):**

- 665/665 observations present by identity, 0 missing, 0 `sequence_gap`,
  0 `out_of_order`;
- 457 unique observations recovered after reconnection (90–92 per node),
  with all 5 nodes draining in parallel for ~131–133 s at 0.68–0.70
  samples/s each;
- 0 BACKLOG duplicates;
- server→PostgreSQL mean 9.0–11.5 ms.

T3-01 is kept under its own condition (`wifi5min_5nodos_sin_flash_nodos2a5`)
and is not aggregated with valid runs.

**T3-03 (2026-10-16), protocol deviation: no power cycle after T3-02.**

- node-001 and node-005 did not reconnect after `WIFI_ON`. They recovered
  only after a manual power cycle. `POWER_OFF` ≈ 06:37:02Z and
  `POWER_ON` ≈ 06:37:25Z are inferred from the data, not logged.
- **Nodes 2–4:** reconnected about 45 s after the mark and drained 93–98
  unique observations in 136–156 s; 0 missing.
- **Nodes 1 and 5:** after the reboot they drained 96/96 old-boot samples
  (6 flash batches) under the previous `boot_counter`. 10 RAM samples per
  node (sequences 251–260) were lost. That tail loss was reconstructed and
  raised no `SAMPLE_SEQUENCE_GAP`, which is the §55.2 T4 limitation.
- **Firmware finding:** after consecutive outages without a power cycle, a
  node can fail to reconnect on its own.

The run is kept under its own condition
(`wifi5min_5nodos_sin_reinicio_previo`).

**T3-04 (2026-10-16, power cycle before the run): valid.**

- 633/633 present, 0 missing, 0 `sequence_gap`, 0 `out_of_order`;
- 546 unique observations recovered after reconnection;
- BACKLOG duplication 26–30 % per node; drain 212–225 s at 0.49–0.51
  unique samples/s.

Valid T3 runs (T3-02 and T3-04, 10 node-runs):

- `f_rx_backlog` 0.690 ± 0.010 Hz;
- unique recovery 0.599 ± 0.098 samples/s;
- BACKLOG duplication 13.6 ± 14.4 %;
- server→PostgreSQL 9.9 ± 0.9 ms;
- LIVE node→PostgreSQL 1.72 ± 0.26 s.

The reception rate is set by PUBACK pacing and is nearly constant;
duplicates lower the unique recovery rate. The `NODE_BACKLOG` event lagged
the first BACKLOG reception by about 2 min (§50, still under investigation).

**T3-05 (2026-10-16): valid.** 669/669 present, 0 missing, 519 unique
observations recovered after reconnection, BACKLOG duplication 7.9–27.9 %
per node.

**T3 is complete with n = 3 valid runs** (T3-02, T3-04, T3-05; proposed
article labels T3-a, T3-b, T3-c), 15 node-runs in total:

- 1 967/1 967 present, 0 gaps;
- `f_rx_backlog` 0.688 ± 0.018 Hz;
- unique recovery 0.584 ± 0.084 samples/s;
- duplication 15.3 ± 12.6 %;
- r(duplication, unique rate) = −0.988;
- server→PostgreSQL 9.9 ± 0.9 ms;
- LIVE node→PostgreSQL 1.69 ± 0.27 s.

Details are in `docs/testing/RESULTADOS_PRUEBAS_RESILIENCIA.md` §6.5.

**Correction to §54.10 item 1 (2026-10-17, verified in PostgreSQL).** The
2026-10-05 replica overlap lost **8 observations**: 1–2 per node on node-001,
node-002, node-004 and node-005, each flagged by `SAMPLE_SEQUENCE_GAP`.
"Only 2 messages received in ~100 s" came from Log Analytics, which missed
log lines; it was not data loss. The incident is not a substitute for T5,
because the backend was intermittently connected, not stopped.

**T4-01 (2026-10-17): complete.** The 5 nodes were power-cycled together and
the hotspot was switched off; only node-001 lost power, 4 min 52 s after
`WIFI_OFF`.

- The old boot (346) delivered sequences 17–64 after the reboot: 48/48
  offline samples, three flash batches, under its original `boot_counter`.
- Sequences 65–74 (10 RAM samples) were lost with no
  `SAMPLE_SEQUENCE_GAP`.
- The tail loss is 10 by both the reference-node method (references 74, 74,
  74, 75) and the clock method.
- The new boot (347) started at 0 with no gaps.
- References: 0 missing, about 105 unique each, reconnection 13.7–17.6 s
  after `WIFI_ON` (second-precision marks).
- T2 was dropped by owner decision: same mechanism as T3.

**T5-01 (2026-10-17): complete.**

- The backend was stopped for about 5 min with the broker and the nodes
  active. The CLI extension 1.3.0b5 has no `az containerapp stop`, so the
  Azure `containerApps/stop` and `start` actions were called through
  `az rest` (api-version 2025-01-01).
- No reception from 07:02:00.7Z to 07:07:45.8Z (345 s). 339 observations
  were lost: 68 per node (67 on node-003), sequences 36–103, each flagged by
  exactly one `SAMPLE_SEQUENCE_GAP`, with no BACKLOG.
- No node availability event was emitted. The outage is visible only as a
  sequence gap and a reception window (§48).
- Backend start: 21.5 s to MQTT connection and 24.8 s to the first
  reception.
- Recorded in `DEPLOYMENT_LOG.md`. All planned tests are now done: T1, T3
  (n = 3), T4 and T5; T2 was dropped.

# 56. Hardware Diagnosis of the 2026-10-27/28 Session

Date: **2026-10-28**. Source: PostgreSQL, read-only; window from 2026-10-27
23:00Z. Firmware and hardware findings only. No server change was made.

## 56.1 node-001: brown-out reset loop, then silence

- The node ran normally (boots 349–352, `POWER_ON`) until 01:05:50Z.
- From 01:06:25Z every boot reports `reset_reason: "BROWNOUT"`.
- `boot_counter` jumped from 353 to 608 in about 22 minutes (for example
  400 → 497 in about 1.5 min). Most resets happened before the node could
  even publish.
- The last reception was at 01:28:40Z (boot 608, uptime 156 s). Nothing has
  arrived since.
- The ADS1115 A0 channel (`VIN_REFERENCE`, about 3.41 V) stayed stable at
  the 5 s sampling resolution, including during the brown-out boots (minimum
  3.209 V once). Heap and RSSI (−44 to −48 dBm) were normal.
- Interpretation, not verified: a fast supply dip on the ESP32 power path,
  for example at Wi-Fi transmit peaks. The ESP32 brown-out detector sees it,
  but a 5 s sample cannot. Check the 5 V adapter, cable, connectors,
  regulator and decoupling.

## 56.2 Nodes 2–5

- **Simultaneous `POWER_ON` resets.** All four nodes rebooted within 1–3 s of
  each other at 23:12, 23:17, 23:23, 23:31, 03:52 and 03:53Z. That points to a
  common power interruption or to manual power cycles; the owner has to
  confirm which.
- **ADS1115 dropouts, with the BME280 and BMP280 still valid on the same I2C
  bus:**
  - node-003: 333 consecutive samples with A0–A3 null, 03:43–03:53Z, boot
    12529;
  - node-005: 54 samples, 03:51–03:53Z.

  Both cleared after the power cycle. The ADS1115 device failed, not the
  whole bus (compare §44.9 and §45.5).
- **Suspect analog channels:**
  - node-004: MQ3 (A1) and MQ9 (A3) sit constantly at about −0.02 V, so they
    carry no signal; the sensor is unpowered or the wiring is open.
  - node-005: MQ3 (A1) and MQ135 (A2) are nearly identical (0.909 vs
    0.910 V), which suggests a short or shared wiring. MQ9 (A3) swings
    0.04–3.08 V, which suggests an intermittent connection.
  - node-003: MQ135 (A2) averages about 0.04 V.

  Low MQ values right after frequent reboots may also reflect heater
  warm-up.
- **DS18B20:** the node-005 probe linked to MQ135 is null in 2 361 of
  2 382 samples. The few nulls on the other probes are single first reads
  after a boot.

## 56.3 Event-layer limitations observed (not changed)

- **Sensor events are suppressed during BACKLOG.** BACKLOG payloads acquired
  without MQTT carry `mqtt_connected: false`, so `node_state` classifies
  them as `DISCONNECTED`, and §46.9 then suppresses sensor transitions. The
  ADS1115 dropouts above produced no `SENSOR_*` event.
- **Misleading `NODE_DISCONNECTED` events.** The same classification emits
  `NODE_DISCONNECTED` with reason `telemetry` while a node is draining
  backlog with valid sensors.

Both are documented limitations of the event heuristic. Observations are
preserved and unaffected.
