import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { analysis, type Chart, type ChartSpec, type SeriesRef } from '../api/analysis'
import { ApiError } from '../api/client'
import { api } from '../api/endpoints'
import { useAuth } from '../auth/AuthProvider'
import { ChartView, seriesLabel, useNodeFields, type Selected } from '../components/ChartView'
import { ObservationSummary } from '../components/Evidence'
import { Icon } from '../components/Icon'
import { ErrorState, Notice, SkeletonBlock } from '../components/States'
import { decodeSpec, defaultSpec, encodeSpec, fromUtcInput, rangePresets, resolveRange, suggestWindow, toUtcInput, windowPresets } from '../lib/chartSpec'
import '../styles/analysis.css'

const kinds = [
  { v: 'time', label: 'En el tiempo' },
  { v: 'xy', label: 'Y frente a X' },
  { v: 'live', label: 'En vivo' },
] as const

/** Constructor de gráficas: /graficas/nueva (?g=especificación) y /graficas/:chartId. */
export function ChartBuilderPage() {
  const { chartId } = useParams()
  const [sp, setSp] = useSearchParams()
  const { tenant } = useAuth()
  const nav = useNavigate()
  const qc = useQueryClient()
  const saved = useQuery({ queryKey: ['chart', chartId], queryFn: () => analysis.chart(chartId!), enabled: !!chartId })
  const fromUrl = useMemo(() => decodeSpec(sp.get('g')), [sp])
  const initialKind = sp.get('tipo') === 'live' ? 'live' : undefined
  const spec: ChartSpec = fromUrl ?? (saved.data?.spec as ChartSpec | undefined) ?? { ...defaultSpec(), ...(initialKind ? { kind: initialKind, range: { mode: 'relative' as const, last_seconds: 900 } } : {}) }
  const setSpec = (next: ChartSpec) => {
    const p = new URLSearchParams(sp)
    p.set('g', encodeSpec(next))
    p.delete('tipo')
    setSp(p, { replace: true })
  }
  const patch = (x: Partial<ChartSpec>) => setSpec({ ...spec, ...x })
  const [name, setName] = useState('')
  const [visibility, setVisibility] = useState<'private' | 'tenant'>('private')
  const [selected, setSelected] = useState<Selected | null>(null)
  useEffect(() => {
    if (saved.data) {
      setName(saved.data.name)
      setVisibility(saved.data.visibility)
    }
  }, [saved.data])

  const save = useMutation({
    mutationFn: async () => {
      const body = { name: name.trim() || 'Gráfica sin nombre', visibility, spec, description: null }
      if (chartId && saved.data) return analysis.updateChart(chartId, { ...body, revision: saved.data.revision })
      return analysis.createChart(tenant!.tenant_id, body)
    },
    onSuccess: (c: Chart) => {
      qc.setQueryData(['chart', c.chart_id], c)
      void qc.invalidateQueries({ queryKey: ['charts'] })
      nav(`/graficas/${c.chart_id}`, { replace: true })
    },
  })
  const archive = useMutation({
    mutationFn: () => analysis.archiveChart(chartId!, saved.data!.revision),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['charts'] })
      nav('/graficas')
    },
  })
  const [copied, setCopied] = useState(false)
  const dirty = !!fromUrl && !!saved.data && JSON.stringify(fromUrl) !== JSON.stringify(saved.data.spec)

  if (chartId && saved.isLoading) return <div className="page"><SkeletonBlock height={420} /></div>
  if (chartId && saved.isError) return <div className="page"><ErrorState error={saved.error} retry={() => void saved.refetch()} /></div>
  const canEdit = !saved.data || saved.data.can_edit
  const { from, to } = resolveRange(spec)

  return (
    <div className="page">
      <p><Link className="link small" to="/graficas">Gráficas</Link></p>
      <div className="page-head" style={{ marginTop: 8, marginBottom: 18 }}>
        <div style={{ minWidth: 0 }}>
          <h1>{saved.data ? saved.data.name : 'Nueva gráfica'}</h1>
          <p>
            {saved.data
              ? <>De <span className="m ink-2">{saved.data.created_by_email}</span>, revisión {saved.data.revision}, {saved.data.visibility === 'tenant' ? 'compartida con el tenant' : 'privada'}.{dirty ? ' Tiene cambios sin guardar.' : ''}</>
              : 'Elige nodos y campos, el eje y el rango. La gráfica se guarda como una vista: los datos siempre se leen de la evidencia, con su identidad.'}
          </p>
        </div>
      </div>

      <div className="builder">
        <div className="builder-side">
          <SeriesPanel spec={spec} onChange={setSpec} />
          <AxisPanel spec={spec} patch={patch} />
          <AnalysisPanel spec={spec} patch={patch} />
          <section className="panel" aria-labelledby="save-h">
            <div className="panel-head"><h2 id="save-h">Guardar y compartir</h2></div>
            <form className="panel-body" onSubmit={(e) => { e.preventDefault(); if (canEdit && spec.series.length) save.mutate() }}>
              <div className="field">
                <label htmlFor="chart-name">Nombre</label>
                <input id="chart-name" className="input" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder="Temperatura de la sala limpia" disabled={!canEdit} />
              </div>
              <div className="field">
                <label htmlFor="chart-vis">Quién la ve</label>
                <select id="chart-vis" className="select" value={visibility} onChange={(e) => setVisibility(e.target.value as 'private' | 'tenant')} disabled={!canEdit}>
                  <option value="private">Solo yo</option>
                  <option value="tenant">Todo el tenant {tenant ? `(${tenant.name})` : ''}</option>
                </select>
              </div>
              {save.isError && <p className="small bad">{save.error instanceof ApiError && save.error.status === 409 ? 'Otra persona la cambió mientras la editabas. Recarga para ver su versión.' : (save.error as Error).message}</p>}
              <div className="flex flex-wrap gap-2">
                <button className="btn btn--primary" type="submit" disabled={!canEdit || !spec.series.length || save.isPending}>{save.isPending ? 'Guardando…' : saved.data ? 'Guardar cambios' : 'Guardar gráfica'}</button>
                <button className="btn" type="button" onClick={() => { void navigator.clipboard?.writeText(window.location.href); setCopied(true); setTimeout(() => setCopied(false), 1600) }}><Icon name={copied ? 'check' : 'copy'} />{copied ? 'Enlace copiado' : 'Copiar enlace'}</button>
                {saved.data?.can_edit && <button className="btn btn--quiet" type="button" onClick={() => archive.mutate()} disabled={archive.isPending}>Archivar</button>}
              </div>
              {!canEdit && <p className="small muted">Solo quien la creó (o el owner del tenant, si es compartida) puede cambiarla. Puedes modificarla aquí y guardarla como nueva copiando el enlace.</p>}
            </form>
          </section>
        </div>

        <div className="stack builder-main" style={{ minWidth: 0 }}>
          <section className="panel">
            <div className="panel-head">
              <div>
                <h2>{spec.series.length ? spec.series.map((s) => seriesLabel(s, new Set(spec.series.map((x) => x.node_id)).size > 1)).join(', ') : 'Vista previa'}</h2>
                {spec.kind !== 'live' && <p className="muted small m">{new Date(from).toISOString().replace('T', ' ').slice(0, 16)}Z → {new Date(to).toISOString().replace('T', ' ').slice(0, 16)}Z · {spec.time_basis === 'server' ? 'recepción en el servidor' : 'reloj del dispositivo'}</p>}
              </div>
              {spec.series.length > 0 && spec.kind !== 'live' && (
                <Link className="btn btn--sm btn--quiet" to={`/consultas?${new URLSearchParams({ nodos: [...new Set(spec.series.map((s) => s.node_id))].join(','), campos: [...new Set([...spec.series.map((s) => s.field), ...(spec.x_field ? [spec.x_field] : [])])].join(','), desde: new Date(from).toISOString(), hasta: new Date(to).toISOString(), reloj: spec.time_basis })}`}>Ver en tabla</Link>
              )}
            </div>
            <div className="panel-body"><ChartView spec={spec} onSelect={setSelected} /></div>
          </section>
          {selected && <SelectedObservation sel={selected} onClose={() => setSelected(null)} />}
        </div>
      </div>
    </div>
  )
}

export function SelectedObservation({ sel, onClose }: { sel: Selected; onClose: () => void }) {
  const q = useQuery({ queryKey: ['obs', sel.observationId], queryFn: () => api.observation(sel.observationId) })
  return (
    <aside className="panel" aria-label="Observación seleccionada">
      <div className="panel-head">
        <h2>Observación de <span className="m">{sel.nodeId}</span></h2>
        <button className="btn btn--quiet btn--sm" onClick={onClose}><Icon name="close" />Cerrar</button>
      </div>
      <div className="panel-body">
        {q.isLoading ? <SkeletonBlock height={260} /> : q.isError ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : q.data ? <ObservationSummary o={q.data} /> : null}
      </div>
    </aside>
  )
}

function SeriesPanel({ spec, onChange }: { spec: ChartSpec; onChange: (s: ChartSpec) => void }) {
  const { tenant } = useAuth()
  const nodes = useQuery({ queryKey: ['nodes', tenant?.tenant_id, 'all'], queryFn: () => api.nodes(tenant!.tenant_id, 'all'), enabled: !!tenant })
  const [node, setNode] = useState('')
  const nodeId = node || nodes.data?.[0]?.node_id || ''
  const fields = useQuery({ queryKey: ['fields', nodeId], queryFn: () => api.fields(nodeId), enabled: !!nodeId })
  const [field, setField] = useState('')
  const fieldPath = field && fields.data?.some((f) => f.path === field) ? field : fields.data?.[0]?.path ?? ''
  const max = spec.kind === 'xy' ? 3 : spec.kind === 'live' ? 6 : 8
  const add = (refs: SeriesRef[]) => {
    const fresh = refs.filter((r) => !spec.series.some((s) => s.node_id === r.node_id && s.field === r.field))
    onChange({ ...spec, series: [...spec.series, ...fresh].slice(0, max) })
  }
  const allNodes = nodes.data?.map((n) => n.node_id) ?? []
  const allFields = useNodeFields(allNodes)
  const sameEverywhere = allNodes.filter((n) => allFields.get(n)?.some((f) => f.path === fieldPath))

  return (
    <section className="panel" aria-labelledby="series-h">
      <div className="panel-head"><h2 id="series-h">Qué se grafica</h2></div>
      <div className="panel-body">
        <div className="field">
          <span className="label" id="kind-l">Tipo</span>
          <div className="seg" role="group" aria-labelledby="kind-l">
            {kinds.map((k) => (
              <button key={k.v} type="button" aria-pressed={spec.kind === k.v} onClick={() => onChange({ ...spec, kind: k.v, ...(k.v === 'live' ? { aggregation: { mode: 'none', window_seconds: null } } : {}) })}>{k.label}</button>
            ))}
          </div>
        </div>
        <div>
          {spec.series.length === 0 ? (
            <p className="muted small">Sin series todavía.</p>
          ) : (
            spec.series.map((s, i) => (
              <div className="series-row" key={`${s.node_id}/${s.field}/${i}`}>
                <i className="swatch" style={{ background: `var(--series-${(i % 6) + 1})` }} aria-hidden />
                <span className="small" style={{ minWidth: 0, overflowWrap: 'anywhere' }}><span className="m">{s.node_id}</span> · <span className="m ink-2">{s.field}</span></span>
                <button type="button" className="btn btn--quiet btn--sm" aria-label={`Quitar ${s.node_id} ${s.field}`} onClick={() => onChange({ ...spec, series: spec.series.filter((_, j) => j !== i) })}><Icon name="close" /></button>
              </div>
            ))
          )}
        </div>
        <div className="field">
          <label htmlFor="add-node">Nodo</label>
          <select id="add-node" className="select m" value={nodeId} onChange={(e) => { setNode(e.target.value); setField('') }} disabled={!nodes.data?.length}>
            {(nodes.data ?? []).map((n) => <option key={n.node_id} value={n.node_id}>{n.node_id}{n.alias ? ` (${n.alias})` : ''}{n.status === 'retired' ? ' · de baja' : ''}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="add-field">{spec.kind === 'xy' ? 'Campo del eje Y' : 'Campo'}</label>
          <select id="add-field" className="select m" value={fieldPath} onChange={(e) => setField(e.target.value)} disabled={!fields.data?.length}>
            {(fields.data ?? []).map((f) => <option key={f.path} value={f.path}>{f.path}{f.unit ? ` (${f.unit})` : ''}</option>)}
          </select>
          <span className="hint">Campos numéricos del JSON Schema del tipo de dispositivo y de lo que el nodo envía.</span>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn btn--sm" disabled={!nodeId || !fieldPath || spec.series.length >= max} onClick={() => add([{ node_id: nodeId, field: fieldPath }])}><Icon name="plus" />Añadir serie</button>
          {sameEverywhere.length > 1 && (
            <button type="button" className="btn btn--sm btn--quiet" disabled={spec.series.length >= max} onClick={() => add(sameEverywhere.map((n) => ({ node_id: n, field: fieldPath })))} title="Superpone el mismo campo de todos los nodos que lo tienen">
              {fieldPath} en {sameEverywhere.length} nodos
            </button>
          )}
        </div>
        {spec.series.length >= max && <p className="small muted">Máximo {max} series en este tipo de gráfica{spec.kind === 'xy' ? ' (los colores dejan de distinguirse con más)' : ''}.</p>}
      </div>
    </section>
  )
}

function AxisPanel({ spec, patch }: { spec: ChartSpec; patch: (x: Partial<ChartSpec>) => void }) {
  const first = spec.series[0]?.node_id ?? ''
  const fields = useQuery({ queryKey: ['fields', first], queryFn: () => api.fields(first), enabled: !!first && spec.kind === 'xy' })
  const r = spec.range
  const rel = r?.mode === 'relative' ? r.last_seconds : null
  const { from, to } = resolveRange(spec)
  return (
    <section className="panel" aria-labelledby="axis-h">
      <div className="panel-head"><h2 id="axis-h">Ejes y rango</h2></div>
      <div className="panel-body">
        {spec.kind === 'xy' && (
          <div className="field">
            <label htmlFor="x-field">Campo del eje X</label>
            <select id="x-field" className="select m" value={spec.x_field ?? ''} onChange={(e) => patch({ x_field: e.target.value || null })}>
              <option value="">Elige un campo</option>
              {(fields.data ?? []).map((f) => <option key={f.path} value={f.path}>{f.path}{f.unit ? ` (${f.unit})` : ''}</option>)}
            </select>
            <span className="hint">X e Y salen siempre de la misma observación; nunca se emparejan mensajes distintos.</span>
          </div>
        )}
        {spec.kind !== 'live' && (
          <>
            <div className="field">
              <span className="label" id="basis-l">{spec.kind === 'xy' ? 'Reloj del rango' : 'Eje de tiempo'}</span>
              <div className="seg" role="group" aria-labelledby="basis-l">
                <button type="button" aria-pressed={spec.time_basis === 'server'} onClick={() => patch({ time_basis: 'server' })} title="server_received_at">Servidor</button>
                <button type="button" aria-pressed={spec.time_basis === 'device'} onClick={() => patch({ time_basis: 'device' })} title="device_utc">Dispositivo</button>
              </div>
            </div>
            <div className="field">
              <span className="label" id="range-l">Rango</span>
              <div className="seg" role="group" aria-labelledby="range-l" style={{ flexWrap: 'wrap' }}>
                {rangePresets.map((p) => <button key={p.v} type="button" aria-pressed={rel === p.v} onClick={() => patch({ range: { mode: 'relative', last_seconds: p.v } })}>{p.label}</button>)}
              </div>
            </div>
            <div className="form-grid" style={{ gridTemplateColumns: 'minmax(0, 1fr)', gap: 10 }}>
              <div className="field">
                <label htmlFor="r-from">Desde (UTC)</label>
                <input id="r-from" type="datetime-local" className="input m" value={toUtcInput(from)} onChange={(e) => { const f = fromUtcInput(e.target.value); if (f !== null && f < to) patch({ range: { mode: 'absolute', from: new Date(f).toISOString(), to: new Date(to).toISOString() } }) }} />
              </div>
              <div className="field">
                <label htmlFor="r-to">Hasta (UTC)</label>
                <input id="r-to" type="datetime-local" className="input m" value={toUtcInput(to)} onChange={(e) => { const t = fromUtcInput(e.target.value); if (t !== null && t > from) patch({ range: { mode: 'absolute', from: new Date(from).toISOString(), to: new Date(t).toISOString() } }) }} />
              </div>
            </div>
          </>
        )}
        {spec.kind === 'live' && <p className="small muted">En vivo se dibuja lo que llega desde que abres la vista (y el último minuto), por recepción en el servidor.</p>}
      </div>
    </section>
  )
}

function AnalysisPanel({ spec, patch }: { spec: ChartSpec; patch: (x: Partial<ChartSpec>) => void }) {
  const agg = spec.aggregation ?? { mode: 'none', window_seconds: null }
  const { from, to } = resolveRange(spec)
  const [tv, setTv] = useState('')
  const [tl, setTl] = useState('')
  const [tk, setTk] = useState<'upper' | 'lower'>('upper')
  const thresholds = spec.thresholds ?? []
  return (
    <section className="panel" aria-labelledby="an-h">
      <div className="panel-head"><h2 id="an-h">Análisis</h2></div>
      <div className="panel-body">
        {spec.kind === 'time' && (
          <>
            <div className="field">
              <span className="label" id="agg-l">Agregación</span>
              <div className="seg" role="group" aria-labelledby="agg-l">
                <button type="button" aria-pressed={agg.mode === 'none'} onClick={() => patch({ aggregation: { mode: 'none', window_seconds: null } })}>Observaciones</button>
                <button type="button" aria-pressed={agg.mode === 'mean'} onClick={() => patch({ aggregation: { mode: 'mean', window_seconds: agg.window_seconds ?? suggestWindow(to - from) } })}>Media</button>
                <button type="button" aria-pressed={agg.mode === 'band'} onClick={() => patch({ aggregation: { mode: 'band', window_seconds: agg.window_seconds ?? suggestWindow(to - from) } })}>Media y mín–máx</button>
              </div>
            </div>
            {agg.mode !== 'none' && (
              <div className="field">
                <label htmlFor="agg-w">Ventana</label>
                <select id="agg-w" className="select" value={agg.window_seconds ?? 60} onChange={(e) => patch({ aggregation: { ...agg, window_seconds: Number(e.target.value) } })}>
                  {windowPresets.map((w) => <option key={w.v} value={w.v}>{w.label}</option>)}
                </select>
              </div>
            )}
          </>
        )}
        {spec.kind !== 'xy' && (
          <div className="field">
            <label htmlFor="ma">{spec.kind === 'live' ? 'Ventana de las estadísticas móviles (valores)' : 'Media móvil (valores)'}</label>
            <input id="ma" type="number" min={2} max={1000} className="input m" value={spec.rolling_points ?? ''} placeholder={spec.kind === 'live' ? '60' : 'sin media móvil'} onChange={(e) => patch({ rolling_points: e.target.value ? Math.max(2, Math.min(1000, Number(e.target.value))) : null })} disabled={spec.kind === 'time' && agg.mode !== 'none'} />
            <span className="hint">Se dibuja discontinua y se marca como derivada: no es una medición.</span>
          </div>
        )}
        {spec.kind !== 'xy' && (
          <div className="field">
            <span className="label">Umbrales</span>
            {thresholds.map((t, i) => (
              <div className="series-row" key={i}>
                <span aria-hidden className="amber">{t.kind === 'upper' ? '▲' : '▼'}</span>
                <span className="small"><span className="m">{t.kind === 'upper' ? '>' : '<'} {t.value}</span> {t.label}</span>
                <button type="button" className="btn btn--quiet btn--sm" aria-label={`Quitar umbral ${t.value}`} onClick={() => patch({ thresholds: thresholds.filter((_, j) => j !== i) })}><Icon name="close" /></button>
              </div>
            ))}
            {thresholds.length < 6 && (
              <div className="thr-row">
                <select className="select" aria-label="Tipo de umbral" value={tk} onChange={(e) => setTk(e.target.value as 'upper' | 'lower')}><option value="upper">Superior</option><option value="lower">Inferior</option></select>
                <input className="input m" aria-label="Valor del umbral" inputMode="decimal" value={tv} onChange={(e) => setTv(e.target.value)} placeholder="valor" />
                <input className="input" aria-label="Etiqueta del umbral" value={tl} maxLength={40} onChange={(e) => setTl(e.target.value)} placeholder="etiqueta" />
                <button type="button" className="btn btn--sm" style={{ gridColumn: '1 / -1', justifySelf: 'start' }} disabled={!Number.isFinite(Number(tv.replace(',', '.'))) || tv === ''} onClick={() => { patch({ thresholds: [...thresholds, { value: Number(tv.replace(',', '.')), label: tl, kind: tk }] }); setTv(''); setTl('') }}>Añadir</button>
              </div>
            )}
            {spec.kind === 'live' && <span className="hint">Al cruzar un umbral, el valor y el registro de recepción lo marcan al momento.</span>}
          </div>
        )}
        {spec.kind === 'time' && (
          <label className="check small"><input type="checkbox" checked={spec.show_marks} onChange={(e) => patch({ show_marks: e.target.checked })} /> Marcar recepciones repetidas, en conflicto y fuera de orden</label>
        )}
        {spec.kind === 'xy' && <Notice>Para comparar el mismo campo de varios nodos en el tiempo usa «En el tiempo»; aquí cada nodo es una nube de puntos.</Notice>}
      </div>
    </section>
  )
}
