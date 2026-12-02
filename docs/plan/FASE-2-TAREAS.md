# Fase 2: tareas derivadas de ADR-002, ADR-003 y ADR-004

> Estado: propuesta, se activa cuando J apruebe los ADRs. Formato de cada tarea según `AGENTS.md` §2. Los modelos siguen el criterio de `AGENTS.md` §2.1 (se empieza por el más barato capaz; se sube un nivel tras dos fallos por capacidad).

## Reparto de cargas

| Agente | Carga | Por qué |
|---|---|---|
| **Claude** (orquestador) | Define cada tarea, revisa el diff contra los ADRs antes de que Codex haga commit, abre los PRs, mantiene ADRs y esta lista | La coherencia metrológica entre tareas es lo más caro de recuperar si se rompe |
| **OpenCode** (implementador) | Todo el código y los tests de T2.2 a T2.9 en worktrees propios | Paralelismo barato; modelo gratis en lo simple, potente en lo crítico |
| **Codex** (validador) | Ejecuta tests, lint (`ruff`), tipos (`mypy --strict` en `worker/`), revisa contra el ADR citado, **hace commit y push**; puntúa variantes | Un segundo modelo distinto reduce errores correlacionados |
| **J** | Aprueba ADRs y PRs; T2.1 (consola HiveMQ); decide T2.10 | Decisiones que cambian el objetivo o tocan servicios externos |

### Ciclo evolutivo (programación genética) en tareas críticas

En las tareas marcadas con **🧬**, OpenCode genera **2 o 3 variantes** en worktrees `--v1`, `--v2`, `--v3` (mismo enunciado, distinta semilla o modelo). Codex las evalúa con la misma función de aptitud y solo la ganadora llega a commit:

1. **Corte duro**: todos los tests de aceptación en verde (si no, aptitud 0).
2. **Integridad**: 0 observaciones perdidas y 0 duplicados canónicos en el banco de resiliencia (T2.8) cuando exista.
3. **Rendimiento**: mensajes/s por réplica y latencia p99 recepción → `COMMIT`.
4. **Simplicidad**: menos líneas y menor complejidad ciclomática como desempate.

Si ninguna variante pasa el corte, Claude reescribe el enunciado (el fallo es del enunciado, no del modelo) antes de subir de modelo.

## Orden y paralelismo

```text
T2.1 (J) ─┐
T2.2 ─────┼─► T2.3 ─┐
          ├─► T2.4 ─┼─► T2.6 🧬 ─┐
          ├─► T2.5 ─┘            ├─► T2.8 ─► T2.9
          └─► T2.7 🧬 ───────────┘
T2.10 (decisión de J) en cualquier momento antes de T2.9
```

T2.3, T2.4, T2.5 y T2.7 pueden ir en paralelo (cuatro worktrees) en cuanto exista T2.2.

## Tareas

### T2.1 Verificar límites reales de HiveMQ Cloud
- **Quién:** J (consola) con Claude. **Dificultad:** baja.
- **Objetivo:** confirmar en el clúster: tamaño máximo de cola por sesión, expiración máxima de sesión, soporte de `$share`, MQTT 5, límite de conexiones y de tráfico, opciones de ACL.
- **Salida:** nota en un ADR nuevo que modifique ADR-002 si alguna cifra difiere (ADR-002, riesgos R1–R5).

### T2.2 Esqueleto del worker y configuración
- **Dificultad:** baja · **Modelo:** gratis (`opencode/big-pickle`) · **Validación:** Codex, modelo barato.
- **Objetivo:** paquete Python `worker/` (3.12, `pyproject.toml`, `pydantic-settings`) que carga la configuración de ADR-002 §2 sin imprimir secretos, con guardas de producción (TLS obligatorio fuera de `localhost`).
- **Archivos:** solo `worker/**` nuevos, y un `.env.v1.example` nuevo si hace falta (ver "Archivos existentes").
- **Aceptación:** tests de que la configuración falla sin TLS en un host remoto, de que `repr(settings)` no contiene contraseñas y de que no aparece la palabra `hivemq` en el código.

### T2.3 Validador del contrato v1
- **Dificultad:** media · **Modelo:** intermedio · **Validación:** Codex, intermedio.
- **Objetivo:** función pura `validate(topic, payload_bytes, registry) -> Accepted | Rejected(code, detail)` que aplica ADR-003 §2–§4 y devuelve la calidad temporal.
- **Archivos:** `worker/contract/**`, tests en `worker/tests/contract/`.
- **Aceptación:** pasan todos los `docs/contracts/v1/examples/valid-*` y fallan todos los `invalid-*`; un test por cada `rejection_code` de ADR-004 §5; claves duplicadas detectadas en cualquier nivel; 16 KiB + 1 byte rechazado; property-based (Hypothesis) que nunca lanza excepción con bytes arbitrarios.

### T2.4 Migración inicial del esquema (Alembic)
- **Dificultad:** alta · **Modelo:** el más potente disponible · **Validación:** Codex, modelo potente.
- **Objetivo:** migración Alembic equivalente al DDL de ADR-004 §8, más los roles de §6.
- **Archivos:** `worker/migrations/**` (o `db/` nuevo), tests de integración con PostgreSQL 16 en Docker.
- **Aceptación:** `upgrade` desde vacío y `downgrade` limpios; `UPDATE`/`DELETE` sobre tablas inmutables fallan; solo se puede fijar `raw_messages.observation_id` una vez; `missing_sequences` devuelve `3` para la secuencia `0,1,4,2`; el rol `iot_worker` no puede borrar.

### T2.5 Huella de observación (RFC 8785)
- **Dificultad:** media · **Modelo:** intermedio · **Validación:** Codex, intermedio.
- **Objetivo:** `observation_sha256(envelope) -> bytes` según ADR-003 §6.
- **Archivos:** `worker/contract/fingerprint.py` y tests.
- **Aceptación:** vectores de prueba de RFC 8785; la huella no cambia si solo cambian `delivery`, `ext`, `node.firmware`, `node.reset_reason`, `schema_version` o el orden de claves; sí cambia con cualquier valor de `data`, `time` o `sampling`.

### T2.6 Repositorio de ingesta transaccional 🧬
- **Dificultad:** alta · **Modelo:** el más potente · **Validación:** Codex, modelo potente.
- **Objetivo:** la transacción de ADR-004 §4 (pasos 2–6): lock por nodo, clasificación, inserciones, `node_state`, auditoría.
- **Depende de:** T2.3, T2.4, T2.5.
- **Aceptación:** tests contra PostgreSQL real de cada clasificación (`NEW`, `GAP` incluido el inicio de arranque con `seq > 0`, `OUT_OF_ORDER`, `DUPLICATED`, `IDENTITY_CONFLICT`) y de `BOOT_REGRESSION`; test de concurrencia con 50 tareas publicando el mismo nodo en paralelo que no produce clasificaciones incoherentes; un rechazo deja fila en `raw_messages` y evento.

### T2.7 Cliente MQTT con ACK tras COMMIT 🧬
- **Dificultad:** alta · **Modelo:** el más potente · **Validación:** Codex, modelo potente.
- **Objetivo:** cliente paho-mqtt 2.x, MQTT 5, `clean_start=False`, expiración de sesión, client ID estable, suscripción `$share`, `manual_ack`, ACK en orden de llegada y solo tras `COMMIT`, desconexión y reconexión ante fallo de persistencia, eventos `WORKER_CONNECTED/DISCONNECTED`.
- **Archivos:** `worker/mqtt/**`, tests de integración con Mosquitto del `docker-compose` existente.
- **Aceptación:** con Mosquitto local: (a) matar el worker con 1 000 mensajes en vuelo y reiniciarlo → 0 identidades perdidas; (b) cortar PostgreSQL 60 s → 0 perdidas, sin ACK durante el corte; (c) dos réplicas con `$share` → cada identidad una sola vez como `NEW`.

### T2.8 Banco de resiliencia v1
- **Dificultad:** media · **Modelo:** intermedio · **Validación:** Codex, intermedio.
- **Objetivo:** adaptar la idea de `scripts/resilience/*` de E-NOSE: simulador de N nodos que cumplen ADR-003 (LIVE, BACKLOG, reinicios, reenvíos, reloj sin sincronizar) y un informe de faltantes por identidad, duplicados, conflictos y latencias.
- **Aceptación:** escenarios "worker caído 5 min" (el del paper) y "BD caída 2 min" con 0 pérdidas sobre Mosquitto; informe reproducible en JSON. Es la función de aptitud de las variantes 🧬.

### T2.9 Nodo de referencia
- **Dificultad:** media · **Modelo:** intermedio.
- **Objetivo:** firmware mínimo de referencia (ESP32 con Arduino/PlatformIO) que cumple ADR-003: `boot_counter` en NVS, `sample_sequence`, `time.source`, backlog local. Sirve de plantilla para otros MCU.
- **Aceptación:** sus mensajes pasan el validador de T2.3; sobrevive a un reinicio sin reutilizar identidades.

### T2.10 Decisión: nodos E-NOSE existentes
- **Quién:** J. Opciones (ADR-003, Consecuencias): actualizar el firmware E-NOSE al contrato v1 o escribir un adaptador `enose/+/telemetry → iot/v1/…` que conserve el crudo original.

## Archivos existentes

La regla vigente de J es modificar solo archivos nuevos. Algunas tareas pedirían tocar archivos que ya existen (`infra/docker-compose.yml` para añadir el worker, `.env.example` para las variables nuevas, el `MQTT_TOPIC` de ejemplo `nodes/+/telemetry` que ADR-003 sustituye por `iot/v1/+/+/telemetry`). Propuesta: hasta que J lo autorice, se crean archivos nuevos (`.env.v1.example`, `infra/docker-compose.worker.yml` como override) y se deja constancia en el PR.
