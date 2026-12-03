import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { analysis, type Condition, type ConditionOp, type QueryRequest, type QueryRow } from '../api/analysis'
import { api } from '../api/endpoints'
import { useAuth } from '../auth/AuthProvider'
import { ClassChip, Identity, TimeQualityChip } from '../components/Bits'
import { digitsFor, useNodeFields } from '../components/ChartView'
import { Icon } from '../components/Icon'
import { PlotTime, type Trace } from '../components/PlotTime'
import { Empty, ErrorState, Notice, SkeletonRows } from '../components/States'
import { sha256Hex } from '../lib/bytes'
import { defaultSpec, encodeSpec, fromUtcInput, rangePresets, toUtcInput } from '../lib/chartSpec'
import { int, num, utc } from '../lib/format'
import { requestFromParams } from '../lib/queryParams'
import '../styles/analysis.css'

const opLabel: Record<ConditionOp, string> = {
  lt: '<', lte: '≤', gt: '>', gte: '≥', eq: '=', ne: '≠', between: 'entre', is_null: 'sin número', is_number: 'con número',
}
const CLASSES = [
  { v: 'NEW', label: 'Nueva' },
  { v: 'GAP', label: 'Tras hueco' },
  { v: 'OUT_OF_ORDER', label: 'Fuera de orden' },
] as const
const QUALITIES = [
  { v: 'SYNCED', label: 'Sincronizado' },
  { v: 'UNSYNCED', label: 'Estimado' },
  { v: 'NO_DEVICE_TIME', label: 'Sin hora' },
] as const

/** /consultas: explorador por nodo, arranque, rango, clasificación y valores de campos. */
export function QueryExplorerPage() {
  const [sp, setSp] = useSearchParams()
  const req = useMemo(() => requestFromParams(sp), [sp])
  const [cursors, setCursors] = useState<(string | null)[]>([null])
  const page = cursors.length - 1
  const q = useQuery({
    queryKey: ['query', req, cursors[page]],
    queryFn: ({ signal }) => analysis.query(req!, { limit: 200, cursor: cursors[page] ?? undefined, with_total: page === 0 }, signal),
    enabled: !!req,
    placeholderData: keepPreviousData,
  })
  const [total, setTotal] = useState<number | null>(null)
  useEffect(() => {
    if (page === 0 && q.data?.total !== undefined && q.data.total !== null) setTotal(q.data.total)
  }, [q.data, page])

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Consultas</h1>
          <p>Busca observaciones por nodo, arranque, rango de fechas, clasificación, calidad del reloj y valores de sus campos. Cada fila es una observación canónica con su identidad; la consulta viaja con su SHA-256 para poder repetirla.</p>
        </div>
      </div>
      <QueryForm key={sp.toString()} initial={req} onRun={(p) => { setCursors([null]); setTotal(null); setSp(p) }} />
      {!req ? (
        <Empty title="Elige al menos un nodo">Marca uno o varios nodos y, si quieres, los campos cuyos valores verás en la tabla. Los demás filtros son opcionales.</Empty>
      ) : q.isLoading ? (
        <SkeletonRows rows={8} cols={8} />
      ) : q.isError ? (
        <ErrorState error={q.error} retry={() => void q.refetch()} />
      ) : !q.data?.items.length ? (
        <Empty title="Ninguna observación cumple la consulta">Amplía el rango o quita algún filtro.</Empty>
      ) : (
        <Results req={req} items={q.data.items} total={total} sha={q.data.query_sha256} fetching={q.isFetching}
          pager={
            <div className="flex flex-wrap items-center gap-2">
              <button className="btn btn--sm" disabled={page === 0} onClick={() => setCursors((c) => c.slice(0, -1))}>Anterior</button>
              <span className="small muted">Página {page + 1}</span>
              <button className="btn btn--sm" disabled={!q.data.next_cursor} onClick={() => setCursors((c) => [...c, q.data!.next_cursor])}>Siguiente</button>
            </div>
          }
        />
      )}
    </div>
  )
}

function QueryForm({ initial, onRun }: { initial: QueryRequest | null; onRun: (p: URLSearchParams) => void }) {
  const { tenant } = useAuth()
  const nodes = useQuery({ queryKey: ['nodes', tenant?.tenant_id, 'all'], queryFn: () => api.nodes(tenant!.tenant_id, 'all'), enabled: !!tenant })
  const [sel, setSel] = useState<string[]>(initial?.node_ids ?? [])
  const fieldsBy = useNodeFields(sel)
  const available = [...new Set(sel.flatMap((n) => (fieldsBy.get(n) ?? []).map((f) => f.path)))]
  const [fields, setFields] = useState<string[]>(initial?.fields ?? [])
  const [basis, setBasis] = useState<'server' | 'device'>(initial?.time_basis ?? 'server')
  const now = Math.ceil(Date.now() / 60_000) * 60_000
  const [from, setFrom] = useState(initial?.from ? toUtcInput(Date.parse(initial.from)) : toUtcInput(now - 86_400_000))
  const [to, setTo] = useState(initial?.to ? toUtcInput(Date.parse(initial.to)) : toUtcInput(now))
  const [boot, setBoot] = useState(initial?.boot_counter?.toString() ?? '')
  const [classes, setClasses] = useState<string[]>(initial?.classifications ?? [])
  const [quality, setQuality] = useState<string[]>(initial?.time_quality ?? [])
  const [delivery, setDelivery] = useState(initial?.delivery_type ?? '')
  const [dup, setDup] = useState(initial?.with_duplicates === true ? 'si' : initial?.with_duplicates === false ? 'no' : '')
  const [conf, setConf] = useState(initial?.with_conflicts === true ? 'si' : initial?.with_conflicts === false ? 'no' : '')
  const [order, setOrder] = useState(initial?.order ?? 'desc')
  const [conds, setConds] = useState<Condition[]>(initial?.conditions ?? [])
  const toggle = (arr: string[], v: string, set: (x: string[]) => void) => set(arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v])

  const submit = () => {
    const p = new URLSearchParams()
    p.set('nodos', sel.join(','))
    if (fields.length) p.set('campos', fields.filter((f) => available.includes(f) || !available.length).join(','))
    if (basis === 'device') p.set('reloj', 'device')
    const f = fromUtcInput(from)
    const t = fromUtcInput(to)
    if (f !== null) p.set('desde', new Date(f).toISOString())
    if (t !== null) p.set('hasta', new Date(t).toISOString())
    if (boot !== '') p.set('arranque', boot)
    if (classes.length) p.set('clases', classes.join(','))
    if (quality.length) p.set('calidad', quality.join(','))
    if (delivery) p.set('entrega', delivery)
    if (dup) p.set('dup', dup)
    if (conf) p.set('conf', conf)
    if (order === 'asc') p.set('orden', 'asc')
    const valid = conds.filter((c) => c.field && (c.op === 'is_null' || c.op === 'is_number' || (c.value !== null && c.value !== undefined && (c.op !== 'between' || (c.value2 !== null && c.value2 !== undefined)))))
    if (valid.length) p.set('cond', JSON.stringify(valid))
    onRun(p)
  }

  return (
    <form className="panel" style={{ marginBottom: 20 }} onSubmit={(e) => { e.preventDefault(); if (sel.length) submit() }} aria-label="Consulta">
      <div className="panel-body stack">
        <div className="form-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))' }}>
          <div className="field">
            <span className="label">Nodos</span>
            <div className="node-pick" role="group" aria-label="Nodos">
              {(nodes.data ?? []).map((n) => (
                <label key={n.node_id}><input type="checkbox" checked={sel.includes(n.node_id)} onChange={() => toggle(sel, n.node_id, setSel)} /><span className="m">{n.node_id}</span>{n.alias && <span className="muted small">{n.alias}</span>}</label>
              ))}
              {!nodes.data?.length && <span className="muted small">Sin nodos en este tenant.</span>}
            </div>
          </div>
          <div className="field">
            <span className="label">Campos a mostrar</span>
            <div className="node-pick" role="group" aria-label="Campos">
              {available.map((f) => <label key={f}><input type="checkbox" checked={fields.includes(f)} onChange={() => toggle(fields, f, setFields)} /><span className="m">{f}</span></label>)}
              {!available.length && <span className="muted small">Elige un nodo para ver sus campos.</span>}
            </div>
          </div>
          <div className="stack" style={{ ['--x' as string]: 0 }}>
            <div className="field">
              <span className="label" id="qb-l">Reloj del rango</span>
              <div className="seg" role="group" aria-labelledby="qb-l">
                <button type="button" aria-pressed={basis === 'server'} onClick={() => setBasis('server')}>Servidor</button>
                <button type="button" aria-pressed={basis === 'device'} onClick={() => setBasis('device')}>Dispositivo</button>
              </div>
            </div>
            <div className="seg" role="group" aria-label="Atajos de rango" style={{ flexWrap: 'wrap' }}>
              {rangePresets.map((r) => <button key={r.v} type="button" onClick={() => { setFrom(toUtcInput(now - r.v * 1000)); setTo(toUtcInput(now)) }}>{r.label}</button>)}
            </div>
            <div className="form-grid" style={{ gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <div className="field"><label htmlFor="q-from">Desde (UTC)</label><input id="q-from" type="datetime-local" className="input m" value={from} onChange={(e) => setFrom(e.target.value)} /></div>
              <div className="field"><label htmlFor="q-to">Hasta (UTC)</label><input id="q-to" type="datetime-local" className="input m" value={to} onChange={(e) => setTo(e.target.value)} /></div>
            </div>
          </div>
        </div>

        <details>
          <summary className="small" style={{ cursor: 'pointer' }}>Filtros de integridad y de valores{(classes.length || quality.length || delivery || dup || conf || boot || conds.length) ? ' (activos)' : ''}</summary>
          <div className="stack" style={{ marginTop: 14 }}>
            <div className="form-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }}>
              <div className="field"><label htmlFor="q-boot">Arranque</label><input id="q-boot" className="input m" inputMode="numeric" value={boot} onChange={(e) => setBoot(e.target.value.replace(/\D/g, ''))} placeholder="todos" /></div>
              <div className="field"><label htmlFor="q-del">Entrega</label><select id="q-del" className="select" value={delivery} onChange={(e) => setDelivery(e.target.value)}><option value="">Todas</option><option value="LIVE">En vivo</option><option value="BACKLOG">Atrasada (backlog)</option></select></div>
              <div className="field"><label htmlFor="q-dup">Repetidas</label><select id="q-dup" className="select" value={dup} onChange={(e) => setDup(e.target.value)}><option value="">Indiferente</option><option value="si">Solo las que llegaron repetidas</option><option value="no">Solo las que llegaron una vez</option></select></div>
              <div className="field"><label htmlFor="q-conf">Conflictos</label><select id="q-conf" className="select" value={conf} onChange={(e) => setConf(e.target.value)}><option value="">Indiferente</option><option value="si">Solo con conflicto de identidad</option><option value="no">Sin conflictos</option></select></div>
              <div className="field"><label htmlFor="q-ord">Orden</label><select id="q-ord" className="select" value={order} onChange={(e) => setOrder(e.target.value as 'asc' | 'desc')}><option value="desc">Más recientes primero</option><option value="asc">Más antiguas primero</option></select></div>
            </div>
            <div className="field"><span className="label">Clasificación de la recepción canónica</span><div className="checks">{CLASSES.map((c) => <label key={c.v}><input type="checkbox" checked={classes.includes(c.v)} onChange={() => toggle(classes, c.v, setClasses)} />{c.label}</label>)}</div></div>
            <div className="field"><span className="label">Calidad del reloj</span><div className="checks">{QUALITIES.map((c) => <label key={c.v}><input type="checkbox" checked={quality.includes(c.v)} onChange={() => toggle(quality, c.v, setQuality)} />{c.label}</label>)}</div></div>
            <div className="field">
              <span className="label">Condiciones sobre valores (todas a la vez)</span>
              {conds.map((c, i) => (
                <div className="cond-row" key={i}>
                  <select className="select m" aria-label="Campo" value={c.field} onChange={(e) => setConds(conds.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)))}>
                    <option value="">campo</option>
                    {available.map((f) => <option key={f} value={f}>{f}</option>)}
                  </select>
                  <select className="select" aria-label="Operación" value={c.op} onChange={(e) => setConds(conds.map((x, j) => (j === i ? { ...x, op: e.target.value as ConditionOp } : x)))}>
                    {(Object.keys(opLabel) as ConditionOp[]).map((o) => <option key={o} value={o}>{opLabel[o]}</option>)}
                  </select>
                  <input className="input m" aria-label="Valor" inputMode="decimal" disabled={c.op === 'is_null' || c.op === 'is_number'} value={c.value ?? ''} onChange={(e) => setConds(conds.map((x, j) => (j === i ? { ...x, value: e.target.value === '' ? null : Number(e.target.value.replace(',', '.')) } : x)))} />
                  <input className="input m" aria-label="Segundo valor" inputMode="decimal" disabled={c.op !== 'between'} value={c.value2 ?? ''} onChange={(e) => setConds(conds.map((x, j) => (j === i ? { ...x, value2: e.target.value === '' ? null : Number(e.target.value.replace(',', '.')) } : x)))} />
                  <button type="button" className="btn btn--quiet btn--sm" aria-label="Quitar condición" onClick={() => setConds(conds.filter((_, j) => j !== i))}><Icon name="close" /></button>
                </div>
              ))}
              {conds.length < 8 && <button type="button" className="btn btn--sm" style={{ justifySelf: 'start' }} onClick={() => setConds([...conds, { field: fields[0] ?? available[0] ?? '', op: 'gt', value: null, value2: null }])}><Icon name="plus" />Añadir condición</button>}
              <span className="hint">Comparan el valor numérico tal como llegó en data. «Sin número» incluye campos ausentes, null o no numéricos.</span>
            </div>
          </div>
        </details>
        <div><button className="btn btn--primary" type="submit" disabled={!sel.length}>Consultar</button></div>
      </div>
    </form>
  )
}

function Results({ req, items, total, sha, pager, fetching }: { req: QueryRequest; items: QueryRow[]; total: number | null; sha: string; pager: React.ReactNode; fetching: boolean }) {
  const [view, setView] = useState<'tabla' | 'grafica'>('tabla')
  const fieldsBy = useNodeFields(req.node_ids)
  const builderLink = useMemo(() => {
    const spec = defaultSpec(req.node_ids.flatMap((n) => (req.fields ?? []).map((f) => ({ node_id: n, field: f }))).slice(0, 8))
    if (req.from && req.to) spec.range = { mode: 'absolute', from: req.from, to: req.to }
    spec.time_basis = req.time_basis
    return `/graficas/nueva?g=${encodeSpec(spec)}`
  }, [req])
  return (
    <div className="stack">
      <div className="flex flex-wrap items-center gap-3">
        <div className="seg" role="group" aria-label="Vista del resultado">
          <button type="button" aria-pressed={view === 'tabla'} onClick={() => setView('tabla')}>Tabla</button>
          <button type="button" aria-pressed={view === 'grafica'} onClick={() => setView('grafica')} disabled={!req.fields?.length}>Gráfica</button>
        </div>
        <span className="small muted">{total !== null ? `${int(total)} observaciones cumplen la consulta` : ''}{fetching ? ' · actualizando…' : ''}</span>
        <span className="small muted m" title="SHA-256 de la consulta canónica">consulta {sha.slice(0, 12)}</span>
        {req.fields?.length ? <Link className="btn btn--sm btn--quiet" to={builderLink}>Abrir en el constructor</Link> : null}
      </div>
      {view === 'tabla' ? (
        <>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>Nodo</th><th>Identidad</th><th>Recepción (UTC)</th><th>Dispositivo (UTC)</th><th>Clasificación</th><th>Llegó</th><th>Reloj</th>
                  {(req.fields ?? []).map((f) => <th key={f} className="m">{f}</th>)}
                </tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.observation_id}>
                    <td data-label="Nodo" className="m small">{r.node_id}</td>
                    <td data-label="Identidad"><Identity boot={r.boot_counter} seq={r.sample_sequence} showNode={false} /></td>
                    <td data-label="Recepción" className="m small cool">{utc(r.server_received_at)}</td>
                    <td data-label="Dispositivo" className="m small">{utc(r.device_utc)}</td>
                    <td data-label="Clasificación"><ClassChip c={r.classification} />{r.conflicts > 0 && <> <span className="chip chip--bad">Conflicto ×{r.conflicts}</span></>}</td>
                    <td data-label="Llegó" className={`m small${r.receptions > 1 ? ' amber' : ''}`}>{r.receptions}×</td>
                    <td data-label="Reloj"><TimeQualityChip q={r.time_quality} /></td>
                    {(req.fields ?? []).map((f) => {
                      const v = r.values[f]
                      const unit = fieldsBy.get(r.node_id)?.find((x) => x.path === f)?.unit
                      return <td key={f} data-label={f} className="m small">{v === null || v === undefined ? <span className="muted">—</span> : typeof v === 'number' ? `${num(v, digitsFor(unit))}${unit ? ` ${unit}` : ''}` : JSON.stringify(v)}</td>
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {pager}
        </>
      ) : (
        <ResultChart req={req} items={items} />
      )}
      <ExportPanel req={req} />
    </div>
  )
}

function ResultChart({ req, items }: { req: QueryRequest; items: QueryRow[] }) {
  const fieldsBy = useNodeFields(req.node_ids)
  const traces: (Trace & { unit: string | null })[] = []
  let i = 0
  for (const n of req.node_ids) for (const f of req.fields ?? []) {
    const rows = items.filter((r) => r.node_id === n).sort((a, b) => Date.parse(a.server_received_at) - Date.parse(b.server_received_at))
    const unit = fieldsBy.get(n)?.find((x) => x.path === f)?.unit ?? null
    const t = req.time_basis === 'device' ? (r: QueryRow) => Date.parse(r.device_utc ?? r.server_received_at) : (r: QueryRow) => Date.parse(r.server_received_at)
    traces.push({ key: `${n}/${f}`, label: req.node_ids.length > 1 ? `${n} · ${f}` : f, color: i++, unit, points: rows.map((r) => ({ x: t(r), y: typeof r.values[f] === 'number' ? (r.values[f] as number) : null, boot: r.boot_counter, seq: r.sample_sequence, id: r.observation_id })) })
  }
  const units = [...new Set(traces.map((t) => t.unit))]
  return (
    <div className="panel"><div className="panel-body stack">
      <Notice>Se grafican las {int(items.length)} filas de esta página de resultados, sin reducir. Para series largas, abre la consulta en el constructor (usa la reducción mín–máx sobre todo el rango).</Notice>
      {units.map((u) => {
        const ts = traces.filter((t) => t.unit === u)
        return <div key={u ?? '-'} className="stack" style={{ ['--x' as string]: 0 }}>
          <PlotTime traces={ts} unit={u} digits={digitsFor(u)} timeLabel={req.time_basis === 'server' ? 'recepción en el servidor' : 'reloj del dispositivo'} />
          <div className="legend">{ts.map((t) => <span key={t.key}><i className="swatch" style={{ background: `var(--series-${(t.color % 6) + 1})` }} />{t.label}{u ? ` (${u})` : ''}</span>)}</div>
        </div>
      })}
    </div></div>
  )
}

function save(data: BlobPart, name: string, type: string) {
  const url = URL.createObjectURL(new Blob([data], { type }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function ExportPanel({ req }: { req: QueryRequest }) {
  const [format, setFormat] = useState<'csv' | 'ndjson'>('csv')
  const m = useMutation({
    mutationFn: async () => {
      const res = await analysis.exportQuery(req, { format })
      return { ...res, computed: await sha256Hex(res.bytes) }
    },
  })
  const r = m.data
  const ok = r ? r.sha256 === r.computed : null
  const name = r ? `consulta-${(r.querySha256 ?? '').slice(0, 12)}-${(r.exportId ?? '').slice(0, 8)}.${format}` : ''
  return (
    <section className="panel" aria-labelledby="exp-h">
      <div className="panel-head"><h2 id="exp-h">Exportar el resultado completo</h2></div>
      <div className="panel-body stack">
        <div className="flex flex-wrap items-center gap-3">
          <div className="seg" role="group" aria-label="Formato">
            <button type="button" aria-pressed={format === 'csv'} onClick={() => setFormat('csv')}>CSV</button>
            <button type="button" aria-pressed={format === 'ndjson'} onClick={() => setFormat('ndjson')}>NDJSON</button>
          </div>
          <button className="btn" type="button" onClick={() => m.mutate()} disabled={m.isPending}><Icon name="download" />{m.isPending ? 'Generando…' : 'Generar y verificar'}</button>
        </div>
        <p className="small muted">Todas las filas (sin paginar), con la consulta y su SHA-256 al inicio del archivo. Si superan 200.000 filas la API se niega a entregar un archivo parcial.</p>
        {m.isError && <ErrorState error={m.error} />}
        {r && (
          ok ? (
            <>
              <Notice tone="ok">SHA-256 verificado en el navegador: <span className="m">{r.computed}</span>. {int(Number(r.rows))} filas.</Notice>
              <div><button className="btn btn--primary" type="button" onClick={() => save(r.bytes as BlobPart, name, r.contentType)}><Icon name="download" />Guardar {name}</button></div>
            </>
          ) : (
            <Notice tone="bad">El SHA-256 no coincide con el que envió la API. No uses este archivo; vuelve a generarlo.</Notice>
          )
        )}
      </div>
    </section>
  )
}
