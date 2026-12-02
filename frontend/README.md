# frontend/

Interfaz web de la plataforma metrológica: login, nodos y su salud, alta de nodos y de tipos de dispositivo, series temporales, integridad por arranque, visor del payload crudo y exportación verificable.

React 19 + TypeScript + Tailwind CSS 4 (Vite), TanStack Query, uPlot. El contexto de producto está en [`PRODUCT.md`](PRODUCT.md) y el sistema visual en [`DESIGN.md`](DESIGN.md).

## Arrancar

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173, con la API simulada
```

Con la API simulada se entra con cualquier correo y la contraseña `demo`. Una franja fija en pantalla avisa de que los datos son generados.

## Conectar la API real

La interfaz consume el contrato [`contract/openapi.yaml`](contract/openapi.yaml) (base `/api/v1`). Para usar `backend/`:

```bash
VITE_API_MOCK=false VITE_API_PROXY=http://localhost:8000 npm run dev
# o, desplegado detrás del mismo origen:
VITE_API_MOCK=false VITE_API_BASE_URL=/api/v1 npm run build
```

Puntos de conexión, todos en `src/api/`:

| Archivo | Qué hace |
|---|---|
| `config.ts` | `VITE_API_MOCK` y `VITE_API_BASE_URL` |
| `client.ts` | `fetch` con Bearer, renovación con `/auth/refresh` ante un 401, errores problem+json **y** `{"detail": ...}` de FastAPI |
| `endpoints.ts` | Una función por operación del contrato; la única capa que conoce rutas |
| `schema.d.ts` | Tipos generados: `npm run contract:types` tras cambiar el contrato |

Si la API cambia un nombre, se toca `endpoints.ts` (y el contrato), no las pantallas.

## Lo que la interfaz garantiza

- La identidad `(node_id, boot_counter, sample_sequence)` aparece en todo dato que se muestra.
- Los tres relojes (dispositivo, recepción, `COMMIT`) se muestran separados y con nombre.
- El payload crudo se muestra como **texto UTF-8 estricto sin reformatear** o en **hexadecimal**; la vista formateada se marca como vista, no evidencia. El SHA-256 se recalcula en el navegador y se compara con el guardado.
- La exportación se descarga, se verifica su SHA-256 contra `X-Export-Sha256` y solo entonces se ofrece guardar; también se puede guardar un manifiesto JSON.
- Las series reducen con mínimo y máximo reales por tramo, nunca interpolan; los `null` del sensor se dibujan como cortes y los huecos de secuencia como franjas.
- La evidencia es de solo lectura: no hay botones para editar ni borrar observaciones, recepciones o eventos.

## Comprobaciones

```bash
npm run typecheck
npm test                                   # vitest: bytes, reducción, errores y mock contra docs/contracts/v1
node scripts/screenshots.mjs shots graphite,paper   # con npm run dev en marcha
```

Los tests validan los payloads que genera el mock contra `docs/contracts/v1/envelope.schema.json` y el esquema de su tipo, para que la interfaz se pruebe con mensajes que el worker aceptaría.

## Estructura

```text
contract/openapi.yaml   contrato REST que consume la interfaz
src/api/                cliente, endpoints y tipos
src/mocks/              API simulada (MSW) con datos deterministas
src/components/         Shell, cinta de secuencias, gráfica, evidencia, estados
src/pages/              pantallas (node/ = pestañas del detalle de nodo)
src/styles/             tokens (tema Console de Hallmark), base y app.css
docs/capturas/          capturas de escritorio y móvil
```
