import { useEffect, useMemo, useRef, useState } from 'react'
import { openLive, type ChartSpec, type LiveObservation, type LiveReception } from '../api/analysis'
import { SequenceTracker, crossed, movingAverage, rollingStats, groupByUnit, type Threshold } from '../lib/chartSpec'
import { int, num, utcMs } from '../lib/format'
import { Identity } from './Bits'
import { PlotTime, type GapBand, type MarkPt, type Trace } from './PlotTime'
import { digitsFor, seriesLabel, useNodeFields, type Selected } from './ChartView'

const MAX_POINTS = 3000
const MAX_LOG = 200

type LogItem = { key: string; t: number; tone: 'bad' | 'warn' | 'cool' | 'muted'; text: string; node: string; boot?: number | null; seq?: number | null }

/**
 * Análisis en vivo: lee de la API (que lee de la BD) por SSE. Lo que se ve es la evidencia ya
 * confirmada, con su identidad; nada se interpola. Estadísticas móviles y umbrales se calculan en
 * el navegador sobre los últimos N valores numéricos y se presentan como derivados.
 */
export function LiveView({ spec, compact = false, onSelect }: { spec: ChartSpec; compact?: boolean; onSelect?: (s: Selected) => void }) {
  const nodes = useMemo(() => [...new Set(spec.series.map((s) => s.node_id))].slice(0, 4), [spec.series])
  const fieldsByNode = useMemo(() => {
    const m = new Map<string, string[]>()
    for (const s of spec.series) m.set(s.node_id, [...new Set([...(m.get(s.node_id) ?? []), s.field])])
    return m
  }, [spec.series])
  const fieldMeta = useNodeFields(nodes)
  const [obs, setObs] = useState<Record<string, LiveObservation[]>>({})
  const [state, setState] = useState<Record<string, string>>({})
  const [log, setLog] = useState<LogItem[]>([])
  const [gaps, setGaps] = useState<(GapBand & { node: string })[]>([])
  const [marks, setMarks] = useState<(MarkPt & { node: string })[]>([])
  const [paused, setPaused] = useState(false)
  const pausedRef = useRef(paused)
  pausedRef.current = paused
  const win = spec.rolling_points ?? 60
  const thresholds = (spec.thresholds ?? []) as Threshold[]
  const thrRef = useRef(thresholds)
  thrRef.current = thresholds
  const specKey = JSON.stringify([nodes, [...fieldsByNode.entries()]])

  useEffect(() => {
    setObs({})
    setLog([])
    setGaps([])
    setMarks([])
    const tracker = new SequenceTracker()
    const seen = new Set<number>()
    const seenRaw = new Set<number>()
    const lastOver = new Map<string, boolean>()
    const lastT = new Map<string, number>()
    const push = (item: LogItem) => setLog((l) => [item, ...l].sort((a, b) => b.t - a.t).slice(0, MAX_LOG))
    const stops = nodes.map((node) =>
      openLive(
        node,
        fieldsByNode.get(node) ?? [],
        (e) => {
          if (e.type === 'observation') {
            const o = e.data
            if (seen.has(o.observation_id)) return
            seen.add(o.observation_id)
            const tr = tracker.observe(node, o.boot_counter, o.sample_sequence)
            setObs((prev) => {
              const arr = [...(prev[node] ?? []), o].sort((a, b) => a.t_server_ms - b.t_server_ms || a.observation_id - b.observation_id)
              return { ...prev, [node]: arr.slice(-MAX_POINTS) }
            })
            const missing = o.classification === 'GAP' && o.prev_sequence !== null ? o.sample_sequence - o.prev_sequence - 1 : tr.missing
            if (missing > 0) {
              const from = o.prev_sequence ?? o.sample_sequence - missing - 1
              setGaps((g) => [...g, { node, color: 0, from: lastT.get(node) ?? null, to: o.t_server_ms, label: '' }].slice(-500))
              push({ key: `g${o.observation_id}`, t: o.t_server_ms, tone: 'bad', node, boot: o.boot_counter, seq: o.sample_sequence, text: `Faltan ${missing} secuencias (${from + 1}…${o.sample_sequence - 1}) antes de esta` })
            }
            lastT.set(node, Math.max(lastT.get(node) ?? 0, o.t_server_ms))
            if (o.classification === 'OUT_OF_ORDER' || tr.outOfOrder) {
              setMarks((m) => [...m, { node, t: o.t_server_ms, y: null, kind: 'OUT_OF_ORDER' as const, color: 0, label: 'Fuera de orden' }].slice(-500))
              push({ key: `o${o.observation_id}`, t: o.t_server_ms, tone: 'cool', node, boot: o.boot_counter, seq: o.sample_sequence, text: 'Llegó fuera de orden (rellena un hueco anterior)' })
            }
            if (tr.newBoot) push({ key: `b${o.observation_id}`, t: o.t_server_ms, tone: 'warn', node, boot: o.boot_counter, seq: o.sample_sequence, text: `Nuevo arranque ${o.boot_counter}` })
            for (const [f, v] of Object.entries(o.values)) {
              const over = crossed(v, thrRef.current)
              const k = `${node}/${f}`
              if (over.length && !lastOver.get(k)) push({ key: `t${o.observation_id}${f}`, t: o.t_server_ms, tone: 'bad', node, boot: o.boot_counter, seq: o.sample_sequence, text: `${f} = ${num(v, 3)} cruza ${over.map((t) => `${t.kind === 'upper' ? '>' : '<'} ${t.label || t.value}`).join(', ')}` })
              if (!over.length && lastOver.get(k)) push({ key: `r${o.observation_id}${f}`, t: o.t_server_ms, tone: 'muted', node, boot: o.boot_counter, seq: o.sample_sequence, text: `${f} vuelve dentro de los umbrales` })
              lastOver.set(k, over.length > 0)
            }
          } else if (e.type === 'reception') {
            const r: LiveReception = e.data
            if (seenRaw.has(r.raw_message_id)) return
            seenRaw.add(r.raw_message_id)
            if (r.validation_status === 'REJECTED') {
              push({ key: `x${r.raw_message_id}`, t: r.t_server_ms, tone: 'bad', node, boot: r.boot_counter, seq: r.sample_sequence, text: `Rechazado: ${r.rejection_code ?? 'sin código'} (recepción ${r.raw_message_id})` })
            } else {
              const kind = r.classification === 'IDENTITY_CONFLICT' ? 'IDENTITY_CONFLICT' : 'DUPLICATED'
              setMarks((m) => [...m, { node, t: r.t_server_ms, y: null, kind, color: 0, label: kind } as MarkPt & { node: string }].slice(-500))
              push({ key: `d${r.raw_message_id}`, t: r.t_server_ms, tone: kind === 'IDENTITY_CONFLICT' ? 'bad' : 'warn', node, boot: r.boot_counter, seq: r.sample_sequence, text: kind === 'IDENTITY_CONFLICT' ? 'Misma identidad con otro contenido (conflicto)' : 'Llegó repetida (se guardó la recepción, no otra observación)' })
            }
          }
        },
        (s) => setState((prev) => ({ ...prev, [node]: s })),
      ),
    )
    return () => stops.forEach((s) => s())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specKey])

  const [frozen, setFrozen] = useState(obs)
  useEffect(() => {
    if (!paused) setFrozen(obs)
  }, [obs, paused])

  const multiNode = nodes.length > 1
  const traces = useMemo(() => {
    const out: (Trace & { unit: string | null; node: string; field: string })[] = []
    spec.series.forEach((s, i) => {
      if (!nodes.includes(s.node_id)) return
      const arr = frozen[s.node_id] ?? []
      const unit = fieldMeta.get(s.node_id)?.find((f) => f.path === s.field)?.unit ?? null
      const label = seriesLabel(s, multiNode)
      const points = arr.map((o) => ({ x: o.t_server_ms, y: o.values[s.field] ?? null, boot: o.boot_counter, seq: o.sample_sequence, id: o.observation_id }))
      out.push({ key: `${s.node_id}/${s.field}/${i}`, label, color: i, points, unit, node: s.node_id, field: s.field })
      const ma = movingAverage(points.map((p) => p.y), win)
      out.push({ key: `${s.node_id}/${s.field}/${i}/ma`, label: `${label} · media móvil ${win}`, color: i, points: points.map((p, j) => ({ x: p.x, y: ma[j] ?? null })), dashed: true, derived: true, unit, node: s.node_id, field: s.field })
    })
    return out
  }, [frozen, spec.series, nodes, fieldMeta, multiNode, win])

  const connected = nodes.every((n) => state[n] === 'en vivo')
  const total = Object.values(obs).reduce((a, x) => a + x.length, 0)
  const groups = groupByUnit(traces)

  return (
    <div className="stack">
      <div className="flex flex-wrap items-center gap-3 small">
        <span className="readout-row"><span className="live-dot" data-on={connected} aria-hidden />{connected ? 'En vivo' : nodes.map((n) => `${n}: ${state[n] ?? 'conectando'}`).join(' · ')}</span>
        <span className="muted">{int(total)} observaciones recibidas en esta vista · se consulta la base de datos cada segundo</span>
        <button type="button" className="btn btn--sm btn--quiet" aria-pressed={paused} onClick={() => setPaused((p) => !p)}>{paused ? 'Reanudar dibujo' : 'Pausar dibujo'}</button>
      </div>
      <StatsGrid traces={traces.filter((t) => !t.derived)} window={win} thresholds={thresholds} />
      {total === 0 ? (
        <div className="panel state"><h3>Esperando observaciones</h3><p>La vista muestra lo que llegue desde el último minuto. Si el nodo no publica, aquí no aparecerá nada; revisa su estado en Nodos.</p></div>
      ) : (
        groups.map((g) => {
          const here = new Set(g.items.map((t) => t.node))
          return (
            <PlotTime
              key={g.unit ?? '-'}
              traces={g.items}
              unit={g.unit}
              digits={digitsFor(g.unit)}
              gaps={gaps.filter((x) => here.has(x.node))}
              marks={marks.filter((x) => here.has(x.node))}
              thresholds={groups.length === 1 ? thresholds : []}
              height={compact ? 220 : 320}
              onSelect={(p, t) => p.id && onSelect?.({ observationId: p.id, nodeId: (t as Trace & { node: string }).node })}
            />
          )
        })
      )}
      {!compact && (
        <section className="panel" aria-label="Eventos de recepción">
          <div className="panel-head"><h2>Recepción</h2><span className="muted small">Huecos, repetidas, conflictos, rechazos y cruces de umbral, del más reciente al más antiguo</span></div>
          {log.length === 0 ? (
            <p className="panel-body muted">Sin incidencias desde que abriste esta vista.</p>
          ) : (
            <ul className="event-log">
              {log.map((l) => (
                <li key={l.key}>
                  <span className="m cool small">{utcMs(l.t).slice(11)}</span>
                  <span>
                    <span className={l.tone === 'bad' ? 'bad' : l.tone === 'warn' ? 'amber' : l.tone === 'cool' ? 'cool' : 'muted'}>{l.text}</span>{' '}
                    <span className="m small muted">{l.node}</span> {l.boot !== undefined && l.boot !== null && <Identity boot={l.boot} seq={l.seq} showNode={false} />}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  )
}

function StatsGrid({ traces, window, thresholds }: { traces: (Trace & { unit: string | null })[]; window: number; thresholds: Threshold[] }) {
  return (
    <div className="stack" style={{ ['--x' as string]: 0 }}>
      {traces.map((t) => {
        const st = rollingStats(t.points.map((p) => p.y), window)
        const d = digitsFor(t.unit)
        const u = t.unit ? ` ${t.unit}` : ''
        const over = crossed(st.last, thresholds)
        return (
          <div key={t.key}>
            <p className="small" style={{ marginBottom: 6 }}><i className="swatch" style={{ background: `var(--series-${(t.color % 6) + 1})`, marginRight: 8 }} />{t.label} <span className="muted">· últimos {int(st.n)} valores (ventana de {window})</span></p>
            <dl className={`stat-grid${over.length ? ' alarm' : ''}`}>
              <div><dt>Último</dt><dd className={over.length ? 'bad' : undefined}>{num(st.last, d)}{u}{over.length ? ' ⚠' : ''}</dd></div>
              <div><dt>Media</dt><dd>{num(st.mean, d)}{u}</dd></div>
              <div><dt>Desv. típica</dt><dd>{num(st.std, d)}{u}</dd></div>
              <div><dt>Mínimo</dt><dd>{num(st.min, d)}{u}</dd></div>
              <div><dt>Máximo</dt><dd>{num(st.max, d)}{u}</dd></div>
            </dl>
          </div>
        )
      })}
    </div>
  )
}
