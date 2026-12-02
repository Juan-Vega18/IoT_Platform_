# frontend/

Interfaz web de la plataforma metrológica: login, nodos y su salud, alta de nodos y de tipos de dispositivo, series temporales, integridad por arranque, visor del payload crudo y exportación verificable.

React 19 + TypeScript + Tailwind CSS 4 (Vite), TanStack Query, uPlot. El contexto de producto está en [`PRODUCT.md`](PRODUCT.md) y el sistema visual en [`DESIGN.md`](DESIGN.md).

## Arrancar

La interfaz habla siempre con la API real de [`backend/`](../backend/API.md). La forma más rápida de tener una con datos es la demo completa:

```bash
docker compose -f infra/demo/docker-compose.demo.yml up --build    # desde la raíz del repo
# → http://localhost:8080   ·   demo@lab.example.org / demo-metrologia
```

Ver [`infra/demo/README.md`](../infra/demo/README.md). Para desarrollar la interfaz con recarga en caliente contra esa demo (o contra una API en `:8000`):

```bash
cd frontend
npm install
VITE_API_PROXY=http://localhost:8080 npm run dev     # http://localhost:5173
```

En producción se sirve detrás del mismo origen que la API (`/api/v1`), como hace [`infra/demo/nginx.conf`](../infra/demo/nginx.conf); así no hace falta CORS y el navegador puede leer las cabeceras `X-Export-*`. Si la API va en otro origen, `VITE_API_BASE_URL` apunta a ella y la API debe exponer esas cabeceras.

## Conexión con la API

Todo está en `src/api/`:

| Archivo | Qué hace |
|---|---|
| `schema.d.ts` | Tipos generados de [`backend/openapi.json`](../backend/openapi.json) con `npm run api:types`. No se edita a mano |
| `types.ts` | Alias legibles de esos tipos y `GetQuery<ruta>`, los parámetros de consulta que declara el OpenAPI |
| `endpoints.ts` | Una función por operación; la única capa que conoce rutas. Los parámetros se tipan con `GetQuery`, así que un parámetro que la API no acepta rompe `npm run typecheck` |
| `client.ts` | `fetch` con Bearer; ante un 401 renueva con `/auth/refresh` una sola vez (peticiones concurrentes comparten la renovación) y repite; si falla, cierra la sesión. Errores problem+json (RFC 9457) |
| `config.ts` | `VITE_API_BASE_URL` y los avisos de demo (`VITE_DEMO_NOTICE`, `VITE_DEMO_LOGIN`) |

Cuando cambia la API: `python backend/scripts/export_openapi.py` y luego `npm run api:types`. `npm test` falla si `schema.d.ts` no corresponde a `backend/openapi.json`.

Algunos campos llegan como texto libre en el OpenAPI (estado de salud, severidad, códigos de rechazo). La interfaz traduce los valores que conoce y muestra **tal cual** cualquier otro, con su código; nunca lo oculta.

## Lo que la interfaz garantiza

- La identidad `(node_id, boot_counter, sample_sequence)` aparece en todo dato que se muestra.
- Los tres relojes (dispositivo, recepción, `COMMIT`) se muestran separados y con nombre.
- El payload crudo se muestra como **texto UTF-8 estricto sin reformatear** o en **hexadecimal**; la vista formateada se marca como vista, no evidencia. El SHA-256 se recalcula en el navegador y se compara con el guardado, y se muestra además la comprobación que hace PostgreSQL sobre los bytes guardados.
- La exportación se descarga sin metadatos embebidos, se verifica su SHA-256 contra `X-Export-Sha256` y solo entonces se ofrece guardar; también se puede guardar un manifiesto JSON con la consulta canónica (`X-Export-Query`).
- Las series las reduce la API con mínimo y máximo reales por tramo, nunca interpoladas; los valores ausentes o `null` se dibujan como cortes y los huecos de secuencia como franjas.
- La evidencia es de solo lectura: no hay botones para editar ni borrar observaciones, recepciones o eventos.

## Comprobaciones

```bash
npm run typecheck
npm test                                   # vitest (bytes, cliente, etiquetas) + tipos al día con backend/openapi.json
node scripts/screenshots.mjs shots graphite,paper   # con la demo en marcha; falla si hay errores de consola o respuestas 4xx/5xx
```

## Estructura

```text
src/api/                cliente, endpoints y tipos generados del OpenAPI del backend
src/components/         Shell, cinta de secuencias, gráfica, evidencia, estados
src/pages/              pantallas (node/ = pestañas del detalle de nodo)
src/styles/             tokens (tema Console de Hallmark), base y app.css
docs/capturas/          capturas de escritorio y móvil contra la demo
Dockerfile              compila y sirve con nginx (contexto: raíz del repo)
```
