# IoT Platform

Plataforma IoT genérica donde **cualquier microcontrolador** (ESP32, ESP8266, Raspberry Pi, RP2040, STM32…) publica **JSON por MQTT con QoS 1** y el servidor lo guarda en PostgreSQL **sin perder ni duplicar observaciones**, para **N nodos** y varios usuarios con login.

Es la evolución del servidor E-NOSE Fase II (5 ESP32 → MQTT → FastAPI → PostgreSQL), cuyo diseño de integridad por observación se publicó en INFONOR 2026. Ver [`docs/`](docs/README.md).

> **Estado:** estructura base y documentación. La lógica todavía no está implementada.

## Arquitectura

```text
 Nodos (cualquier MCU)                Broker MQTT                    Servidor
┌──────────────┐  QoS 1, JSON   ┌───────────────────┐  $share/ingesta/...  ┌──────────────────┐
│ ESP32 / 8266 │ ─────────────▶ │ EMQX o Mosquitto  │ ───────────────────▶ │ worker/ (N réplicas)│
│ Raspberry Pi │  sesión        │ sesiones          │  QoS 1, sesión       │ ACK manual tras   │
│ otros        │  persistente   │ persistentes      │  persistente         │ COMMIT            │
└──────────────┘                └───────────────────┘                      └─────────┬────────┘
                                                                                     │ INSERT
                                                                                     ▼
                                     ┌──────────────────┐   lectura      ┌──────────────────────┐
                                     │ backend/ FastAPI │ ◀───────────── │ PostgreSQL           │
                                     │ login, REST, WS  │                │ (TimescaleDB opcional)│
                                     └──────────────────┘                └──────────────────────┘
```

Decisión tomada (ver [ADR-001](docs/architecture/decisions/ADR-001-arquitectura-de-ingesta.md)):

1. **Broker propio** (EMQX o Mosquitto; la elección final sigue abierta).
2. **Worker de ingesta** separado de la API, suscrito con **suscripción compartida** (`$share/...`), **QoS 1**, **sesión persistente** y **client ID estable** por réplica.
3. **ACK manual después del `COMMIT`**: el worker solo confirma el mensaje al broker cuando ya está guardado. Si el worker cae antes, el broker lo reentrega.
4. **PostgreSQL** como fuente de verdad, con **TimescaleDB opcional** para series de tiempo.
5. **Backend FastAPI** con login de usuario, registro de nodos y consulta de datos.

## Estructura del repositorio

```text
.
├── AGENTS.md          reglas para los agentes (Claude, OpenCode, Codex), ramas y worktrees
├── backend/           API FastAPI: login, usuarios, nodos, consulta (sin implementar)
├── worker/            consumidor MQTT de ingesta con ACK manual (sin implementar)
├── infra/             docker-compose con broker (Mosquitto o EMQX) y PostgreSQL
├── docs/              documentación, paper, legado E-NOSE y ADRs
├── .env.example       variables de entorno de ejemplo, sin valores reales
└── .gitignore
```

## Arranque local de la infraestructura

```bash
cp .env.example .env          # rellena las contraseñas localmente; .env no se sube a Git
cd infra
docker compose --env-file ../.env --profile mosquitto up -d   # o --profile emqx
```

Detalle en [`infra/README.md`](infra/README.md).

## Contrato del mensaje (borrador)

```json
{
  "schema_version": "1",
  "node":     { "id": "dev-001", "boot_counter": 12, "firmware": "x.y.z" },
  "time":     { "timestamp_utc": "2026-12-02T18:00:00Z", "ntp_synced": true },
  "sampling": { "sample_sequence": 4812 },
  "delivery": { "type": "LIVE" },
  "data":     { "...": "campos libres del dispositivo" }
}
```

La identidad de cada observación es `(node.id, node.boot_counter, sampling.sample_sequence)`. `data` se guarda íntegro en JSONB. El contrato se cerrará como ADR antes de implementarlo ([visión y requisitos](docs/plataforma-nueva/VISION_Y_REQUISITOS.md)).

## Cómo se trabaja

El desarrollo es multiagente: **Claude** orquesta, **OpenCode** implementa y **Codex** valida y hace los commits. Las reglas están en [`AGENTS.md`](AGENTS.md).

## Seguridad

No se suben secretos a Git: ni contraseñas, ni tokens (por ejemplo el del bot de Telegram), ni cadenas de conexión reales, ni logs de experimentos. Usa `.env` local o el gestor de secretos del entorno.
