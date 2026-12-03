# Importador de los datos reales de E-NOSE Fase II

Lleva las observaciones que los cinco nodos E-NOSE enviaron entre el 2026-08-11 y el
2026-10-01 a la plataforma nueva, **por el mismo código de ingesta del worker**, para usarlas
como demo con datos reales. El esquema de origen y cómo se obtuvo están en
[`docs/legacy-enose/DATOS_E-NOSE.md`](../../docs/legacy-enose/DATOS_E-NOSE.md).

```text
copia de seguridad (pg_dump 18)                      plataforma v1
        │  restaurar_y_exportar.sh                         ▲
        ▼                                                  │ IngestRepository.handle (worker)
PostgreSQL 18 temporal ──exportar_legado.py──▶ JSONL.gz ──cargar.py──▶ raw_messages / observations
                         (seudonimiza la red)   (1 línea por recepción)    / audit_events
```

## Uso rápido: la demo con datos reales

```bash
docker compose -f infra/demo/docker-compose.demo.yml -f infra/demo/docker-compose.enose.yml up --build
```

Además de la demo de siempre aparece el tenant **`enose-fase2`** con `node-001` … `node-005`
(tipo `enose-v2` v2). Las fechas son de agosto a octubre de 2026: en la interfaz elige ese
rango. Los campos graficables están en `lecturas.*` (p. ej. `lecturas.mq135_rs_ohms`,
`lecturas.mq135_temperature_c`, `lecturas.bme280_humidity_pct`) y también en
`environment.*`, `device_health.*` y `connectivity.*`.

Por defecto carga la **muestra** del repositorio. Para cargar **todo**:

```bash
sh importadores/enose/restaurar_y_exportar.sh ~/Documents/ChatGPT/E_NOSE_BACKUPS/enose-20261001T195026Z.dump ~/enose-datos
ENOSE_DATOS_DIR=~/enose-datos ENOSE_ARCHIVO=enose-completo.jsonl.gz \
  docker compose -f infra/demo/docker-compose.demo.yml -f infra/demo/docker-compose.enose.yml up --build
```

Para que la clasificación coincida con la tabla de abajo, carga el completo **en una base
vacía** (`down -v` antes): si cargas primero la muestra y después el resto, los arranques
antiguos llegan después de los nuevos y la plataforma marca, con razón, `BOOT_REGRESSION`.

## Qué contiene

| Archivo | Qué es |
|---|---|
| `muestra/enose-muestra.jsonl.gz` | 3 598 recepciones (544 KB): los nodos 002–005 completos y 7 arranques completos de `node-001` (0, 12, 72, 73, 81, 116, 172), elegidos para que aparezcan todas las clasificaciones. Nunca se parte un arranque. |
| `muestra/MANIFIESTO.json` | SHA-256, recuentos por nodo y estado de E-NOSE, arranques incluidos |
| `restaurar_y_exportar.sh` | Comprueba el SHA-256 del volcado, lo restaura en un `postgres:18` temporal y exporta todo |
| `exportar_legado.py` | Lee `message_instances` en orden de recepción (transacción de solo lectura) y escribe el JSONL.gz. Salida reproducible byte a byte (`mtime=0`, claves ordenadas) |
| `enose_legado/convertir.py` | Fila de E-NOSE → mensaje v1 (topic, bytes, `server_received_at`) |
| `enose_legado/redaccion.py` | Seudónimos para los datos de red personales |
| `cargar.py` | Alta del tenant y los nodos por la API y carga por `IngestRepository.handle`; reanudable e idempotente |
| `tests/` | 11 pruebas: contrato, identidad, reconstrucción del original, huellas, privacidad |

El completo son 18 628 recepciones y pesa 2,6 MB comprimido; no se sube al repositorio
porque son los datos del experimento del paper: se generan desde la copia local.

## Cómo se convierte (sin inventar nada)

- **Identidad intacta:** `node.id`, `node.boot_counter` y `sampling.sample_sequence` pasan
  tal cual. El importador se niega a convertir una fila si el payload no coincide con las
  columnas que E-NOSE extrajo al recibirla.
- **Dos tiempos separados:** el del dispositivo va a `time.device_utc` (`source = NTP` si
  `ntp_synced`; si no había reloj, `source = NONE` y sin `device_utc`, que es lo que E-NOSE
  enviaba: `timestamp_utc = ""` y `unix_epoch_s = 0`). El del servidor es el
  `server_received_at` **original** de E-NOSE, no el de la carga.
- **Payload original reconstruible:** `data` lleva las secciones de hardware sin cambios y
  `ext.enose_legado.original` el resto (`schema_version`, `node` con su alias, `time`,
  `sampling`, `delivery`). `data ∪ original` es el payload de E-NOSE (lo comprueba un test).
  `ext.enose_legado.payload_sha256` es el SHA-256 del `payload::text` original, antes de
  seudonimizar, para verificarlo contra la copia de seguridad.
- **`data.lecturas`:** copia plana de valores que ya están en `data` (la API no enumera
  arrays y sin esto no habría nada que graficar). Nunca son valores calculados.
- **Supuesto declarado:** 1 968 mensajes de agosto no traen `delivery` (firmware anterior al
  backlog en flash, que solo publicaba al tomar la muestra). Se cargan como `LIVE` con
  `ext.enose_legado.delivery_declarado = false`.
- **Procedencia:** en `raw_messages`, `receiver_id = importador-enose` y
  `broker_id = hivemq-cloud-enose-fase2`.

## Privacidad

El firmware enviaba en `connectivity.wifi` el SSID, el BSSID, la MAC y la IP local. Se
sustituyen por seudónimos estables (`redactado-wifi-1`, `redactado-ap-3`…), así que se sigue
viendo si el nodo cambió de red o de punto de acceso sin saber cuál era. La tabla de
equivalencias no se guarda. Nada de esto sale de las carpetas
`E_NOSE_EXPERIMENT_HARNESS/results` (donde estaban los logs con el token de Telegram): el único
origen es la base de datos.

## Resultado de la carga completa (base vacía)

18 628 recepciones → **14 079 observaciones**, exactamente las filas de `measurements` de
E-NOSE. Todas cumplen el contrato (13 678 `SYNCED`, 4 950 `NO_DEVICE_TIME`).

| Nodo | E-NOSE clasificó | La plataforma v1 clasifica |
|---|---|---|
| node-001 | accepted 13 114, duplicated 4 420, sequence_gap 17, out_of_order 1 | NEW 13 097, DUPLICATED 4 314, **IDENTITY_CONFLICT 106**, GAP 33, OUT_OF_ORDER 2 |
| node-002 | accepted 118, duplicated 45, sequence_gap 3 | NEW 116, DUPLICATED 45, GAP 5 |
| node-003 | accepted 573, duplicated 33 | NEW 573, DUPLICATED 33 |
| node-004 | accepted 165, duplicated 27 | NEW 165, DUPLICATED 27 |
| node-005 | accepted 88, duplicated 24 | NEW 88, DUPLICATED 24 |

Las diferencias son hallazgos sobre los datos, no errores de la conversión:

1. **106 conflictos de identidad que E-NOSE contó como duplicados.** En el arranque 0 de
   `node-001` (2026-08-11) el firmware aún no guardaba `boot_counter` en NVS: varios
   arranques reales usaron la misma identidad `(node-001, 0, n)` con mediciones distintas.
   E-NOSE comparaba solo la identidad y descartó esas mediciones como repetidas; la huella
   JCS de ADR-003 §6 las separa y las conserva.
2. **Huecos al inicio de un arranque.** v1 marca `GAP` cuando la primera muestra recibida de
   un arranque no es la 0 (p. ej. `node-002` arranque 7 empieza en la 4: se perdieron 0–3).
   E-NOSE solo detectaba huecos entre dos muestras recibidas.
3. **Un fuera de orden más** (`node-001`, arranque 210, muestra 82): E-NOSE lo aceptó; v1 ve
   que la 83 ya había llegado.
4. **18 `BOOT_REGRESSION`**: mensajes `LIVE` con un `boot_counter` menor que el máximo ya
   visto (los reinicios del contador en agosto).

## Pruebas

```bash
cd worker && uv venv --python 3.12 .venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest ../importadores/enose/tests -q
```
