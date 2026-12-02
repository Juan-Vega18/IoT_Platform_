# Simulador de nodos (`simulator/`)

Servicio que ejecuta los **nodos simulados que se crean desde la interfaz** (pantalla *Simulador*). Cada nodo simulado publica por MQTT al **broker real**, así que sus mensajes recorren el mismo camino que los de un nodo físico:

```text
interfaz ──API──▶ simulated_nodes (PostgreSQL) ◀──lee── simulator/ ──MQTT QoS 1──▶ broker ──▶ worker ──▶ PostgreSQL
```

La API **no publica en MQTT** (AGENTS.md §7.6): solo guarda la configuración deseada. Este servicio la lee cada `SIM_POLL_S` segundos, arranca, detiene o reinicia nodos, e informa su estado en las columnas `reported_*` de `simulated_nodes` (las únicas que su rol `iot_simulator` puede escribir).

## Qué reutiliza

La lógica de identidad viene de [`worker/bench/simulator.py`](../worker/bench/simulator.py) (banco de resiliencia, T2.8), que **no se modifica**: `PlatformNode` (en `src/simulator/node.py`) es una subclase de `SimulatedNode`. Por eso un nodo simulado cumple ADR-003 igual que el banco:

- `boot_counter` se persiste en disco **antes** de publicar y sube en cada reinicio;
- `sample_sequence` empieza en 0 en cada arranque, +1 por muestra tomada;
- backlog en archivo que solo se vacía con el PUBACK; al reconectar se reenvía como `BACKLOG` con la misma observación;
- reloj `NTP`, `ESTIMATED` (con desfase configurable) o `NONE`.

Lo que añade la subclase:

| Configuración (interfaz) | Efecto en la plataforma |
|---|---|
| Campos: base, amplitud, periodo, ruido, % de nulos | `data` con onda senoidal + ruido gaussiano; `null` cuando "falla el sensor" |
| Constantes | Campos fijos (p. ej. `sensor_status: "OK"`) |
| `gap_rate` | Muestras tomadas que nunca se envían → `GAP` |
| `duplicate_rate` | Reenvío de una observación ya confirmada → `DUPLICATED` |
| `reboot_every_s` | Reinicio: nuevo `boot_counter`, secuencia desde 0 |
| `outage_every_s` + `outage_duration_s` | Corte de red: acumula y reenvía como `BACKLOG` |
| Cambio de configuración | Sube `config_revision`; el servicio reinicia el nodo (nuevo arranque) |

Un nodo simulado es un nodo normal del registro con `hardware.platform = "simulated"` en su ficha. **Sus datos no son mediciones**; la interfaz lo marca siempre.

## Variables de entorno

| Variable | Por defecto | Qué es |
|---|---|---|
| `SIM_DATABASE_URL` | (obligatoria) | Login miembro de `iot_simulator` |
| `SIM_MQTT_HOST` / `SIM_MQTT_PORT` | `127.0.0.1` / 8883 (1883 sin TLS) | Broker |
| `SIM_MQTT_TLS` | `true` | Sin TLS solo contra `localhost` (misma regla que el worker, ADR-002 §1) |
| `SIM_MQTT_USERNAME` / `SIM_MQTT_PASSWORD` | — | Credencial de servicio en el broker (HiveMQ Cloud: una credencial del clúster con permiso de publicación en `iot/v1/#`) |
| `SIM_MQTT_CA_FILE` | CA del sistema | CA del broker |
| `SIM_STATE_DIR` | `/var/lib/iot-simulator` | `boot_counter` y backlog de cada nodo (debe persistir) |
| `SIM_BENCH_DIR` | `../worker` | Carpeta que contiene `bench/simulator.py` |
| `SIM_POLL_S` | 2 | Segundos entre reconciliaciones |
| `SIM_MAX_NODES` | 50 | Tope del servicio; la API limita además a 10 en marcha por tenant |

Los nodos simulados no reciben credencial MQTT propia: publica el servicio con la suya. Con el plan gratuito de HiveMQ Cloud (cola ~1000 mensajes, ADR-007) conviene no pasar de unos pocos nodos a 1 Hz.

## Uso

```bash
pip install ./simulator
SIM_DATABASE_URL=postgresql://iot_simulator_login:...@host/db SIM_MQTT_HOST=... python -m simulator
```

En la demo (`infra/demo`) corre como servicio `simulador-ui`.

## Pruebas

```bash
pip install -e "./worker[dev]" -e "./backend[dev]" -e "./simulator[dev]"
cd simulator && pytest
```

`tests/test_service.py` necesita PostgreSQL 16 (`IOT_TEST_PG_ADMIN_URL`) y `mosquitto` instalado; sin ellos se salta (con `IOT_TEST_REQUIRE_INFRA=1` falla).
