# Análisis, consultas y gráficas guardadas

Todo lo de este módulo lee de la evidencia ya persistida (solo lectura, `READ ONLY REPEATABLE READ`); nada lee del broker.

| Ruta | Qué hace |
|---|---|
| `POST /query/observations` | Explorador: varios nodos, rango por reloj de servidor o dispositivo, arranque, clasificación, calidad, entrega, duplicadas, conflicto y condiciones sobre campos del payload. Paginación keyset con cursor atado a la huella de la consulta. |
| `POST /query/export` | Misma consulta en CSV o NDJSON, con metadatos embebidos y `X-Export-Sha256` (hash del contenido) y `X-Export-Query-Sha256` (hash de la consulta canónica). Más de `max_rows` → 413. |
| `GET /nodes/{id}/xy` | Dispersión Y frente a X; X e Y salen de la misma observación. Por encima del límite se reduce por rejilla y cada punto dice cuántas representa. |
| `GET /nodes/{id}/marks` | Recepciones repetidas, conflictos de identidad y fuera de orden, para dibujarlas sobre la serie. |
| `GET /nodes/{id}/live` | SSE. Sondea la BD cada segundo con 10 s de solape y deduplica por id; vuelve a comprobar el acceso en cada vuelta. Los huecos llevan `prev_sequence`. |
| `/tenants/{t}/charts`, `/charts/{id}`, `/tenants/{t}/dashboards`, `/dashboards/{id}` | Gráficas y tableros guardados (`app/charts`). Guardan qué dibujar, nunca valores. Concurrencia optimista por `revision` (409), archivado en lugar de borrado, auditoría `CHART_*` y `DASHBOARD_*`. |

Una gráfica privada solo la ve su autor. Una compartida la ve todo el tenant y la edita su autor o un owner. Los nodos de otro tenant responden 404, igual que los inexistentes.

Migración: `api_0002_graficas_tableros` (triggers de guarda: identidad inmutable, `revision` exactamente +1, sin DELETE ni TRUNCATE).
