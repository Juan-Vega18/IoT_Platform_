import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../../api/endpoints'
import type { Node, TimeBasis } from '../../api/types'
import { ObservationSummary } from '../../components/Evidence'
import { Icon } from '../../components/Icon'
import { TimeSeriesChart } from '../../components/TimeSeriesChart'
import { Empty, ErrorState, Notice, SkeletonBlock } from '../../components/States'
import { int } from '../../lib/format'

const ranges = [
  { v: '1h', label: '1 h', h: 1 },
  { v: '6h', label: '6 h', h: 6 },
  { v: '24h', label: '24 h', h: 24 },
  { v: '48h', label: '48 h', h: 48 },
] as const

export function SeriesTab({ node }: { node: Node }) {
  const [sp, setSp] = useSearchParams()
  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(sp)
    for (const [k, v] of Object.entries(patch)) {
      if (v === null) next.delete(k)
      else next.set(k, v)
    }
    setSp(next, { replace: true })
  }
  const fields = useQuery({ queryKey: ['fields', node.node_id], queryFn: () => api.fields(node.node_id) })
  // Campo por defecto: el primero que trae valor numérico en la última observación. El esquema
  // puede declarar campos opcionales que este nodo nunca envía; elegir uno vacío por defecto
  // mostraría una gráfica sin datos sin que nada esté mal.
  const last = useQuery({
    queryKey: ['obs-last', node.node_id],
    queryFn: () => api.observations(node.node_id, { limit: 1, order: 'desc' }),
    enabled: !sp.get('campo'),
  })
  const lastData = last.data?.items[0]?.data
  const withValue = fields.data?.find((x) => typeof readPath(lastData, x.path) === 'number')
  const field = sp.get('campo') ?? (last.isPending && !sp.get('campo') ? '' : (withValue ?? fields.data?.[0])?.path ?? '')
  const rangeV = (sp.get('rango') ?? '24h') as (typeof ranges)[number]['v']
  const hours = ranges.find((r) => r.v === rangeV)?.h ?? 24
  const basis = (sp.get('reloj') ?? 'server') as TimeBasis
  const obsId = sp.get('obs') ? Number(sp.get('obs')) : null
  // Ventana anclada al minuto para que la caché sirva entre recargas cercanas.
  const to = useMemo(() => Math.ceil(Date.now() / 60_000) * 60_000, [rangeV, basis, field]) // eslint-disable-line react-hooks/exhaustive-deps
  const series = useQuery({
    queryKey: ['series', node.node_id, field, rangeV, basis, to],
    queryFn: ({ signal }) => api.series(node.node_id, { field, time_basis: basis, from: new Date(to - hours * 3_600_000).toISOString(), to: new Date(to).toISOString(), max_points: 3000 }, signal),
    enabled: !!field,
    placeholderData: keepPreviousData,
  })
  const obs = useQuery({ queryKey: ['obs', obsId], queryFn: () => api.observation(obsId!), enabled: obsId !== null })
  const f = fields.data?.find((x) => x.path === field)
  const digits = f?.unit === 'Ω' || f?.unit === 'Pa' ? 0 : f?.unit === 'V' ? 4 : 2
  const nulls = series.data?.points.filter((p) => p[1] === null).length ?? 0

  return (
    <div className="stack">
      <div className="toolbar">
        <div className="field" style={{ minWidth: 240 }}>
          <label htmlFor="campo">Magnitud</label>
          <select id="campo" className="select m" value={field} onChange={(e) => set({ campo: e.target.value, obs: null })} disabled={!fields.data}>
            {(fields.data ?? []).map((x) => (
              <option key={x.path} value={x.path}>{x.path}{x.unit ? ` (${x.unit})` : ''}</option>
            ))}
          </select>
        </div>
        <div className="field">
          <span className="label" id="rango-l">Ventana</span>
          <div className="seg" role="group" aria-labelledby="rango-l">
            {ranges.map((r) => (
              <button key={r.v} type="button" aria-pressed={rangeV === r.v} onClick={() => set({ rango: r.v === '24h' ? null : r.v })}>{r.label}</button>
            ))}
          </div>
        </div>
        <div className="field">
          <span className="label" id="reloj-l">Eje de tiempo</span>
          <div className="seg" role="group" aria-labelledby="reloj-l">
            <button type="button" aria-pressed={basis === 'server'} onClick={() => set({ reloj: null })} title="server_received_at">Recepción en el servidor</button>
            <button type="button" aria-pressed={basis === 'device'} onClick={() => set({ reloj: 'device' })} title="device_utc">Reloj del dispositivo</button>
          </div>
        </div>
      </div>

      {fields.isError ? (
        <ErrorState error={fields.error} retry={() => void fields.refetch()} />
      ) : series.isLoading || !field ? (
        <SkeletonBlock height={380} />
      ) : series.isError ? (
        <ErrorState error={series.error} retry={() => void series.refetch()} />
      ) : !series.data?.points.length ? (
        <Empty title="Sin observaciones en esta ventana">
          {basis === 'device' ? 'Con el reloj del dispositivo se excluyen las observaciones sin hora del dispositivo. Prueba con la recepción en el servidor o con una ventana mayor.' : 'Prueba con una ventana mayor.'}
        </Empty>
      ) : (
        <div className="split">
          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>{f?.description ?? field}</h2>
                <p className="muted small">
                  <span className="m">{field}</span>
                  {f?.unit ? `, en ${f.unit}` : ''}. {int(series.data.total_points)} observaciones en la ventana.
                </p>
              </div>
              {series.isFetching && <span className="muted small">Actualizando…</span>}
            </div>
            <div className="panel-body">
              <TimeSeriesChart series={series.data} digits={digits} selectedId={obsId} onSelect={(p) => set({ obs: String(p[4]) })} />
              <div className="legend" style={{ marginTop: 10 }}>
                <span><i style={{ background: 'var(--color-cool)', height: 2 }} />Valor recibido</span>
                <span><i style={{ background: 'var(--color-bad-soft)', borderTop: '3px solid var(--color-bad)' }} />Secuencias que faltan</span>
                <span><i style={{ borderLeft: '1px dashed var(--color-muted)', width: 1, borderRadius: 0 }} />Nuevo arranque</span>
              </div>
            </div>
            {(series.data.downsampled || nulls > 0 || basis === 'device') && (
              <div className="panel-body stack" style={{ borderTop: '1px solid var(--color-rule)', ['--x' as string]: 0 }}>
                {series.data.downsampled && (
                  <Notice>Se dibujan {int(series.data.points.length)} de {int(series.data.total_points)} puntos: el mínimo y el máximo reales de cada tramo. No se interpola ni se promedia. Arrastra sobre la gráfica para ampliar.</Notice>
                )}
                {nulls > 0 && <Notice tone="warn">{int(nulls)} observaciones no traen un número en <span className="m">{field}</span> (el valor es null o el campo no viene en data). Se dibujan como cortes; no son huecos de secuencia.</Notice>}
                {basis === 'device' && <Notice>Ordenado por el reloj del nodo. Las observaciones con reloj estimado pueden desplazarse respecto a la recepción; las que no traen hora quedan fuera.</Notice>}
              </div>
            )}
          </div>
          <aside className="panel" aria-label="Observación seleccionada">
            <div className="panel-head">
              <h2>Observación</h2>
              {obsId !== null && <button className="btn btn--quiet btn--sm" onClick={() => set({ obs: null })}><Icon name="close" />Cerrar</button>}
            </div>
            <div className="panel-body">
              {obsId === null ? (
                <p className="muted">Haz clic en un punto de la gráfica para ver su identidad, sus tres relojes, su contenido y cada vez que llegó.</p>
              ) : obs.isLoading ? (
                <SkeletonBlock height={300} />
              ) : obs.isError ? (
                <ErrorState error={obs.error} retry={() => void obs.refetch()} />
              ) : obs.data ? (
                <ObservationSummary o={obs.data} />
              ) : null}
            </div>
          </aside>
        </div>
      )}
    </div>
  )
}

/** Lee una ruta con puntos dentro de data (p. ej. "env.temperature_c"). */
function readPath(data: unknown, path: string): unknown {
  let cur: unknown = data
  for (const k of path.split('.')) {
    if (cur === null || typeof cur !== 'object') return undefined
    cur = (cur as Record<string, unknown>)[k]
  }
  return cur
}
