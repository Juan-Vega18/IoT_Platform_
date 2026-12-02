# Nodo de referencia (T2.9)

Firmware mínimo para **ESP32 y ESP8266** (Arduino + PlatformIO) que publica observaciones con el contrato v1 ([ADR-003](../../docs/architecture/decisions/ADR-003-contrato-del-mensaje.md)). Sirve de plantilla para otros MCU: toda la lógica del contrato está en `lib/contract/` (C++ puro, sin Arduino ni memoria dinámica) y solo `src/` depende de la plataforma.

## Qué garantiza

| Regla (ADR-003) | Cómo |
|---|---|
| `boot_counter` persistido **antes** de publicar (§5.1) | `src/boot_store.cpp`: NVS (`Preferences`) en ESP32, EEPROM emulada con magia + CRC32 en ESP8266. Se escribe y se **relee para verificar**; si falla, el nodo reintenta y no publica nada. |
| NVS vacía tras borrado (§5.4) | Usa `IOT_INITIAL_BOOT_COUNTER`, que entrega la plataforma al dar de alta el nodo. Si la plataforma provisiona un valor mayor que el guardado, se respeta: el contador nunca baja. |
| `sample_sequence` desde 0, +1 por muestra **tomada** (§3) | Se consume también si el sensor falla: se envía `temperature_c: null` + `sensor_status`. Un atraso del bucle no "recupera" tomas. |
| Tiempo de la toma con su fuente (§3–§4) | `NTP` mientras la última sincronización tenga < 1 h; después `ESTIMATED`; sin sincronización en este arranque, `NONE` sin `device_utc`. `uncertainty_ms = base + deriva_ppm × edad`. `uptime_ms` es de 64 bits (no se desborda a los 49 días). |
| Reenvío = mismos bytes (§5.3) | La observación se serializa una sola vez al tomarla; cada intento añade solo `delivery` (`LIVE` en el primer intento inmediato, `BACKLOG` después, con `attempt`). Probado en `test/host`. |
| QoS 1 + sesión persistente (ADR-002) | Librería `256dpi/MQTT` (lwmqtt): `publish` QoS 1 espera el PUBACK; `clean_session=false` y client id = `node_id`. MQTT 3.1.1 (la alternativa que admite ADR-002). |
| Backlog local | Cola FIFO en RAM (64 × 896 B en ESP32, 24 × 640 B en ESP8266; ver *Autonomía sin broker*). Una entrada sale **solo tras PUBACK**. Si se llena, cae la más antigua y se cuenta en `dropped` del mensaje `status`; el servidor la verá como `GAP`. Al arrancar se comprueba que el peor caso de mensaje cabe en la ranura. |
| `status` y Last Will (§8) | `online: true` al conectar y cada minuto (con `backlog`, `dropped`, `rssi_dbm`), LWT retenido `online: false`. No consumen `sample_sequence`. |
| Sin secretos en el repo | Credenciales e identidad en `include/secrets.h` (ignorado). TLS con verificación de la CA obligatorio salvo `-D IOT_ALLOW_INSECURE_MQTT`. |

El nodo **no inventa datos**: sin sensor publica `null` + `NOT_PRESENT`. La lectura real se conecta en `readSensor()` de `src/main.cpp`.

## Autonomía sin broker

El backlog guarda una observación por toma, así que la autonomía es `ranuras × periodo`. Pasado ese tiempo sin PUBACK empiezan a caer las más antiguas (contadas en `status.dropped`, visibles como `GAP` en el servidor).

| Placa | Ranuras × bytes | RAM del backlog | Autonomía a 5 s (por defecto) | a 1 s |
|---|---|---|---|---|
| ESP32 | 64 × 896 B | ≈ 56 KB (`.bss`) | 320 s (5 min 20 s) | 64 s |
| ESP8266 | 24 × 640 B | ≈ 15 KB (`.bss`) | 120 s (2 min) | 24 s |

Se ajusta con `IOT_BACKLOG_SLOTS` y `IOT_SAMPLE_PERIOD_MS`. Límite medido en el ESP32 (compilación de J, PR #6): 128 ranuras desbordan la DRAM estática en 39 616 B; 80 enlazan (RAM 36,8 %). Para autonomías de horas hace falta el backlog en flash (ver *Pendiente*), no más RAM.

## Uso

```bash
cd firmware/reference-node
cp include/secrets.example.h include/secrets.h   # rellenar Wi-Fi, broker, CA, tenant, node_id
pio run -e esp32dev -t upload -t monitor         # o -e nodemcuv2 para ESP8266
```

Para un Mosquitto local sin TLS: en `secrets.h` pon `IOT_MQTT_TLS 0`, `IOT_MQTT_PORT 1883` y compila con `build_flags = ... -D IOT_ALLOW_INSECURE_MQTT`.

## Pruebas

- `tools/host_test.sh`: compila `lib/contract` con g++, ejecuta los tests (identidad, reloj, backlog, serialización, peor caso de tamaño, rechazos en origen) y valida todos los mensajes generados contra `docs/contracts/v1/envelope.schema.json` y el esquema de `generic-env`, sin claves duplicadas y ≤ 16 KiB. Requiere `pip install jsonschema`.
- CI (`.github/workflows/firmware-reference-node.yml`): lo anterior más `pio run` de `ci-esp32` y `ci-esp8266`, que compilan con `secrets.example.h` (`-D IOT_CI_BUILD`; esos binarios no se flashean).

Cuando exista el validador del worker (T2.3), la aceptación final de T2.9 es que estos mensajes pasen por él.

## Pendiente

- Backlog persistente en flash (LittleFS) para no perder la cola si el nodo se reinicia sin red.
- Fuente `RTC`/`GPS` (ganchos en `ClockState.sync_source`).
- Prueba en hardware: reinicio durante una desconexión y verificación en la BD de que no se reutilizan identidades.
