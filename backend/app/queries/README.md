# API de consultas (`app.queries`)

Endpoints REST **de solo lectura** sobre la evidencia de la plataforma metrológica
(ADR-003, ADR-004, ADR-006). Se monta bajo `/api/v1` (lo hace `app/main.py` si el
paquete existe). Las formas de respuesta siguen el contrato del frontend
(`frontend/contract/openapi.yaml`), con algunos añadidos compatibles.

## Garantías

| Garantía | Cómo |
|---|---|
| Solo lectura | Cada petición abre `REPEATABLE READ, READ ONLY` con `statement_timeout` de 30 s (`deps.get_read_db`). Los tests conectan con el rol `iot_api` y comprueban que un `INSERT` falla. |
| Filtro por tenant | Todo nodo se resuelve con `deps.get_node_scope`: nodo → tenant → `tenant_members` (rol ≥ viewer, usuario activo) o administrador de plataforma. Si no es visible: **404** (no se revela que existe). Los listados sin nodo se limitan a los tenants del usuario. |
| Una sola instantánea | Las secciones del informe de integridad y el recuento + filas de una exportación ven los mismos datos. |
| Tiempos separados | `device_utc` (y su texto original `device_utc_raw`), `server_received_at` y `persisted_at` se devuelven por separado, con `time_source` y `time_quality`. `server_minus_device_ms` se calcula en la consulta, nunca se guarda. |
| Bytes crudos intactos | `/raw-messages/{id}` devuelve los bytes exactos en base64 y el SHA-256 **recalculado por PostgreSQL** junto al guardado. `/raw-messages/{id}/payload` entrega los bytes tal cual con `Repr-Digest` (RFC 9530). |
| Sin truncar en silencio | Una exportación que supera `max_rows` responde 413; no hay archivos parciales. |
| Sin interpolar | `/series` reduce con min/max por cubeta conservando observaciones reales, y lo declara (`downsampled`, `reduction`). |

## Endpoints

| Ruta | Qué devuelve |
|---|---|
| `GET /nodes/{node_id}/observations` | Observaciones canónicas paginadas por cursor. `time_basis=server\|device\|sequence`, `order=asc\|desc` (por defecto desc), `from`/`to` (instantes con zona, `[from, to)`), `boot_counter`, `from_sequence`/`to_sequence`, `time_quality`, `delivery_type`, `include_data`, `limit` ≤ 1000. Cada fila trae `receptions` (veces que llegó la identidad) y la `classification` de la recepción canónica. `device` excluye `NO_DEVICE_TIME`. |
| `GET /observations/{observation_id}` | Una observación y todas sus recepciones (canónica, `DUPLICATED`, `IDENTITY_CONFLICT`). |
| `GET /nodes/{node_id}/fields` | Campos numéricos de `data` según el JSON Schema del tipo de dispositivo (y, para objetos abiertos, los de la última observación). Unidad derivada del sufijo del nombre (ADR-003 §7). |
| `GET /nodes/{node_id}/series` | Puntos `[t_ms, valor, boot_counter, sample_sequence, observation_id]` de un campo; reducción min/max si hay más de `max_points`. |
| `GET /nodes/{node_id}/aggregates` | Por ventana fija (`window_seconds`, origen en `from`): `n_observations`, `n_numeric`, min, max, media, desviación típica muestral y calidad temporal. |
| `GET /nodes/{node_id}/integrity` | Por arranque: primera/última secuencia, observadas, faltantes hoy, huecos actuales (`missing_sequences`), huecos detectados y ya rellenados, duplicados, fuera de orden, conflictos, calidad temporal, LIVE/BACKLOG, firmware y motivo de reinicio, regresión de arranque. Más rechazos por código, eventos críticos, caídas del receptor y `status` (OK / DEGRADED / CRITICAL) con sus limitaciones. |
| `GET /nodes/{node_id}/gaps` | Huecos actuales paginados. |
| `GET /audit-events` | Eventos visibles para el usuario (`node_id`, `severity`, `event_type`, `from`/`to`), más recientes primero. |
| `GET /raw-messages` | Recepciones sin bytes (`node_id`, `validation_status`, `classification`, `boot_counter`, `sample_sequence`, `from`/`to`). Un rechazo sin nodo registrado pertenece al tenant de su topic `iot/v1/{tenant}/…`. |
| `GET /raw-messages/{id}` | Bytes exactos (base64 y, si es UTF-8, texto), verificación del SHA-256 y enlace a la recepción canónica. |
| `GET /raw-messages/{id}/payload` | Los bytes exactos (`application/octet-stream`). |
| `GET /nodes/{node_id}/export` | `format=csv\|ndjson\|parquet`. Ver abajo. |

### Exportación

- Filas: una por observación canónica (`record_type=observation`) con identidad, los tres
  tiempos, calidad, `observation_sha256`, `payload_sha256`, `raw_message_id`, receptor y
  broker; `fields=a,b.c` añade columnas `data.a`, `data.b.c`; `include_data` añade
  `data_json`; `include_raw` añade `payload_base64`; `include_duplicates` añade las
  recepciones `DUPLICATED`/`IDENTITY_CONFLICT` (`record_type=reception`, sin copiar datos de
  la canónica: su contenido está en sus bytes).
- Procedencia en cabeceras: `X-Export-Id`, `X-Export-Sha256` (cuerpo completo),
  `X-Export-Query`, `X-Export-Generated-At`, `X-Export-Rows`.
- Procedencia dentro del archivo: CSV con líneas `# clave: valor` al inicio y `# fin: filas=N`
  al final (`embed_metadata=false` las quita; con pandas: `read_csv(..., comment="#")`);
  Parquet con la clave `iot.export` en los metadatos del esquema; NDJSON con
  `embed_metadata=true` añade una primera línea `record_type=export_metadata`.
- Los metadatos incluyen `db_snapshot` (`pg_current_snapshot()`), tenant, nodo, tipo de
  dispositivo y los parámetros canónicos.

## Índices (migración `worker/migrations/versions/0003_indices_consultas.py`)

Se crean con `CREATE INDEX CONCURRENTLY` (no bloquean la ingesta). El efecto medido está
en `backend/tests/queries/bench/RESULTADOS.md`.

## Tests

```bash
docker compose -f infra/docker-compose.test.yml up -d postgres
cd backend && pytest tests/queries
```

`tests/queries/conftest.py` crea una BD temporal, aplica las migraciones del worker,
siembra un escenario conocido (huecos, fuera de orden, duplicado, conflicto, rechazos,
reloj ausente, caída del receptor) y conecta la API con `SET ROLE iot_api`.
`test_e2e_auth.py` usa el login real del módulo `app.core` (se omite si no está).

## Banco de rendimiento

```bash
cd backend/tests/queries/bench
python seed_bench.py --dsn postgresql://…/iot_bench --nodes 24 --obs-per-node 500000 \
    --hot-node-obs 3000000 --jobs 4          # SOLO en una BD desechable
python bench_api.py --dsn postgresql://…/iot_bench --label con-indices --out resultados/
```
