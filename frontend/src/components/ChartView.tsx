import { keepPreviousData, useQueries } from '@tanstack/react-query'
import { useMemo } from 'react'
import { analysis, type ChartSpec, type SeriesRef } from '../api/analysis'
import { api } from '../api/endpoints'
import type { Field } from '../api/types'
import { groupByUnit, movingAverage, resolveRange } from '../lib/chartSpec'
import { int } from '../lib/format'
import { PlotTime, markLabel, type BootLine, type GapBand, type MarkPt, type Pt, type Trace } from './PlotTime'
import { PlotXY, type XYTrace } from './PlotXY'
import { ErrorState, Notice, SkeletonBlock, Empty } from './States'
import { LiveView } from './LiveView'

export type Selected = { observationId: number; nodeId: string }

export function seriesLabel(s: SeriesRef, multiNode: boolean) {
  if (s.label) return s.label
  return multiNode ? `${s.node_id} · ${s.field}` : s.field
}

export function digitsFor(unit: string | null | undefined) {
  return unit === 'Ω' || unit === 'Pa' ? 0 : unit === 'V' ? 4 : 2
}

/** Unidades y descripciones de los campos de cada nodo de la especificación. */
export function useNodeFields(nodeIds: string[]) {
  const qs = useQueries({ queries: nodeIds.map((n) => ({ queryKey: ['fields', n], queryFn: () => api.fields(n), staleTime: 60_000 })) })
  return useMemo(() => {
    const m = new Map<string, Field[]>()
    nodeIds.forEach((n, i) => m.set(n, qs[i]?.data ?? []))
    return m
  }, [nodeIds, qs])
}

/** Dibuja una especificación de gráfica con datos reales de la API. */
export function ChartView({ spec, onSelect, compact = false }: { spec: ChartSpec; onSelect?: (s: Selected) => void; compact?: boolean }) {
  if (!spec.series.length) return <Empty title="Añade una serie">Elige un nodo y un campo para empezar a graficar.</Empty>
  if (spec.kind === 'live') return <LiveView spec={spec} compact={compact} onSelect={onSelect} />
  if (spec.kind === 'xy') return <XYView spec={spec} onSelect={onSelect} />
  return <TimeView spec={spec} onSelect={onSelect} compact={compact} />
}

function TimeView({ spec, onSelect, compact }: { spec: ChartSpec; onSelect?: (s: Selected) => void; compact: boolean }) {
  const { from, to } = resolveRange(spec)
  const fromIso = new Date(from).toISOString()
  const toIso = new Date(to).toISOString()
  const agg = spec.aggregation ?? { mode: 'none' as const, window_seconds: null }
  const nodes = [...new Set(spec.series.map((s) => s.node_id))]
  const multiNode = nodes.length > 1
  const fields = useNodeFields(nodes)
  const perSeries = Math.max(400, Math.floor(6000 / spec.series.length))

  const seriesQ = useQueries({
    queries: spec.series.map((s) =>
      agg.mode === 'none'
        ? {
            queryKey: ['series', s.node_id, s.field, spec.time_basis, fromIso, toIso, perSeries],
            queryFn: ({ signal }: { signal: AbortSignal }) => api.series(s.node_id, { field: s.field, time_basis: spec.time_basis, from: fromIso, to: toIso, max_points: perSeries }, signal),
            placeholderData: keepPreviousData,
          }
        : {
            queryKey: ['aggregates', s.node_id, s.field, spec.time_basis, fromIso, toIso, agg.window_seconds],
            queryFn: ({ signal }: { signal: AbortSignal }) => analysis.aggregates(s.node_id, { field: s.field, time_basis: spec.time_basis, from: fromIso, to: toIso, window_seconds: agg.window_seconds ?? 60 }, signal),
            placeholderData: keepPreviousData,
          },
    ),
  })
  const marksQ = useQueries({
    queries: nodes.map((n) => ({
      queryKey: ['marks', n, spec.time_basis, fromIso, toIso],
      queryFn: ({ signal }: { signal: AbortSignal }) => analysis.marks(n, { time_basis: spec.time_basis, from: fromIso, to: toIso }, signal),
      enabled: spec.show_marks && agg.mode === 'none',
    })),
  })

  const loading = seriesQ.some((q) => q.isLoading)
  const error = seriesQ.find((q) => q.isError)?.error

  const built = useMemo(() => {
    const traces: (Trace & { unit: string | null; node: string })[] = []
    const gaps: (GapBand & { node: string })[] = []
    const boots: (BootLine & { node: string })[] = []
    let downsampled = 0
    let total = 0
    let nulls = 0
    spec.series.forEach((s, i) => {
      const d = seriesQ[i]?.data
      if (!d) return
      const f = fields.get(s.node_id)?.find((x) => x.path === s.field)
      const unit = f?.unit ?? null
      const label = seriesLabel(s, multiNode)
      let points: Pt[]
      if ('points' in d) {
        points = d.points.map((p) => ({ x: p[0], y: p[1], boot: p[2], seq: p[3], id: p[4] }))
        total += d.total_points
        if (d.downsampled) downsampled++
        nulls += d.points.filter((p) => p[1] === null).length
        // Huecos y arranques: una vez por nodo, aunque se grafiquen varios campos suyos.
        if (!gaps.some((g) => g.node === s.node_id) && !boots.some((b) => b.node === s.node_id)) {
          for (const g of d.gaps ?? []) gaps.push({ node: s.node_id, color: i, from: g.from_t_ms ?? null, to: g.to_t_ms ?? null, label: `${s.node_id}: faltan ${g.from_seq}…${g.to_seq}` })
          for (const b of d.boots ?? []) boots.push({ node: s.node_id, t: b.first_t_ms, boot: b.boot_counter, label: multiNode ? `${s.node_id} arranque ${b.boot_counter}` : `arranque ${b.boot_counter}` })
        }
      } else {
        const w = (d.window_seconds ?? 60) * 1000
        points = d.buckets.map((b) => {
          const x = Date.parse(b.bucket_start)
          return { x, y: b.mean ?? null, agg: { n: b.n_observations, nNumeric: b.n_numeric, end: Math.min(x + w, Date.parse(b.bucket_end)), min: b.min ?? null, max: b.max ?? null } }
        })
        total += d.buckets.reduce((a, b) => a + b.n_observations, 0)
      }
      traces.push({ key: `${s.node_id}/${s.field}/${i}`, label, color: i, points, band: agg.mode === 'band', unit, node: s.node_id })
      if (spec.rolling_points && agg.mode === 'none') {
        const ma = movingAverage(points.map((p) => p.y), spec.rolling_points)
        traces.push({ key: `${s.node_id}/${s.field}/${i}/ma`, label: `${label} · media móvil ${spec.rolling_points}`, color: i, points: points.map((p, j) => ({ x: p.x, y: ma[j] ?? null })), dashed: true, derived: true, unit, node: s.node_id })
      }
    })
    const marks: (MarkPt & { node: string })[] = []
    nodes.forEach((n, ni) => {
      const m = marksQ[ni]?.data
      if (!m || !spec.show_marks || agg.mode !== 'none') return
      const tr = traces.find((t) => t.node === n && !t.derived)
      const byId = new Map(tr?.points.map((p) => [p.id, p.y]) ?? [])
      for (const it of m.items) marks.push({ node: n, t: it.t_ms, y: byId.get(it.observation_id) ?? null, kind: it.kind, color: 0, label: markLabel[it.kind] })
    })
    return { traces, gaps, boots, marks, downsampled, total, nulls, marksTruncated: marksQ.some((q) => q.data?.truncated) }
  }, [spec, seriesQ, marksQ, fields, multiNode, nodes, agg.mode])

  if (loading) return <SkeletonBlock height={compact ? 260 : 380} />
  if (error) return <ErrorState error={error} retry={() => seriesQ.forEach((q) => void q.refetch())} />
  if (!built.traces.some((t) => t.points.length)) {
    return <Empty title="Sin observaciones en este rango">{spec.time_basis === 'device' ? 'Con el reloj del dispositivo se excluyen las observaciones sin hora. Prueba con la recepción en el servidor o con un rango mayor.' : 'Prueba con un rango mayor o revisa que el nodo esté enviando.'}</Empty>
  }
  const groups = groupByUnit(built.traces)
  const timeLabel = spec.time_basis === 'server' ? 'recepción en el servidor' : 'reloj del dispositivo'
  const thresholds = spec.thresholds ?? []
  return (
    <div className="stack">
      {groups.map((g) => {
        const nodesHere = new Set(g.items.map((t) => t.node))
        return (
          <div key={g.unit ?? 'sin-unidad'} className="stack" style={{ ['--x' as string]: 0 }}>
            {groups.length > 1 && <p className="small muted">Eje en <span className="m">{g.unit ?? 'sin unidad'}</span>. Las magnitudes con otra unidad van en su propio panel; nunca comparten eje.</p>}
            <PlotTime
              traces={g.items}
              unit={g.unit}
              digits={digitsFor(g.unit)}
              gaps={built.gaps.filter((x) => nodesHere.has(x.node))}
              boots={built.boots.filter((x) => nodesHere.has(x.node))}
              marks={built.marks.filter((x) => nodesHere.has(x.node))}
              thresholds={groups.length === 1 ? thresholds : []}
              timeLabel={timeLabel}
              height={compact ? 240 : undefined}
              xRange={[from, to]}
              onSelect={(p, t) => p.id && onSelect?.({ observationId: p.id, nodeId: (t as Trace & { node: string }).node })}
            />
            <Legend traces={g.items} hasGaps={built.gaps.some((x) => nodesHere.has(x.node))} hasMarks={built.marks.some((x) => nodesHere.has(x.node))} hasThresholds={groups.length === 1 && thresholds.length > 0} />
          </div>
        )
      })}
      {!compact && (
        <div className="stack" style={{ ['--x' as string]: 0 }}>
          {agg.mode !== 'none' && <Notice>Cada punto es la media de una ventana de {agg.window_seconds} s calculada sobre observaciones canónicas (sin duplicados ni conflictos){agg.mode === 'band' ? '; la banda va del mínimo al máximo real de la ventana' : ''}. Las ventanas vacías no se dibujan. Pasa el cursor para ver cuántas observaciones entran en cada una.</Notice>}
          {built.downsampled > 0 && <Notice>{built.downsampled === 1 ? 'Una serie se dibuja reducida' : `${built.downsampled} series se dibujan reducidas`}: de cada tramo se conservan el mínimo y el máximo reales. No se interpola ni se promedia. Arrastra para ampliar. Hay {int(built.total)} observaciones en el rango.</Notice>}
          {built.nulls > 0 && <Notice tone="warn">{int(built.nulls)} observaciones no traen un número en su campo (null o ausente). Se dibujan como cortes; no son huecos de secuencia.</Notice>}
          {built.marksTruncated && <Notice tone="warn">Hay más de 5.000 recepciones especiales en el rango; solo se marcan las primeras. Acota el rango para verlas todas.</Notice>}
        </div>
      )}
    </div>
  )
}

function Legend({ traces, hasGaps, hasMarks, hasThresholds }: { traces: Trace[]; hasGaps: boolean; hasMarks: boolean; hasThresholds: boolean }) {
  return (
    <div className="legend">
      {traces.map((t) => (
        <span key={t.key}><i className="swatch" style={{ background: `var(--series-${(t.color % 6) + 1})`, height: t.derived ? 2 : 4, opacity: t.derived ? 0.8 : 1 }} />{t.label}</span>
      ))}
      {hasGaps && <span><i style={{ background: 'var(--color-bad-soft)', borderTop: '3px solid var(--color-bad)' }} />Secuencias que faltan</span>}
      {hasMarks && (
        <>
          <span><span aria-hidden style={{ color: 'var(--color-accent)' }}>◇</span>Llegó repetida</span>
          <span><span aria-hidden style={{ color: 'var(--color-bad)' }}>✕</span>Conflicto de identidad</span>
          <span><span aria-hidden style={{ color: 'var(--color-cool)' }}>△</span>Fuera de orden</span>
        </>
      )}
      {hasThresholds && <span><i style={{ borderTop: '2px dashed var(--color-accent)', height: 0, borderRadius: 0 }} />Umbral</span>}
    </div>
  )
}

function XYView({ spec, onSelect }: { spec: ChartSpec; onSelect?: (s: Selected) => void }) {
  const { from, to } = resolveRange(spec)
  const fromIso = new Date(from).toISOString()
  const toIso = new Date(to).toISOString()
  const series = spec.series.slice(0, 3)
  const x = spec.x_field ?? ''
  const qs = useQueries({
    queries: series.map((s) => ({
      queryKey: ['xy', s.node_id, x, s.field, spec.time_basis, fromIso, toIso],
      queryFn: ({ signal }: { signal: AbortSignal }) => analysis.xy(s.node_id, { x, y: s.field, time_basis: spec.time_basis, from: fromIso, to: toIso, max_points: 4000 }, signal),
      enabled: !!x,
      placeholderData: keepPreviousData,
    })),
  })
  if (!x) return <Empty title="Elige el campo del eje X">Una dispersión empareja dos campos de la misma observación.</Empty>
  if (qs.some((q) => q.isLoading)) return <SkeletonBlock height={380} />
  const err = qs.find((q) => q.isError)?.error
  if (err) return <ErrorState error={err} retry={() => qs.forEach((q) => void q.refetch())} />
  const multi = new Set(series.map((s) => s.node_id)).size > 1
  const traces: XYTrace[] = series.map((s, i) => ({ key: `${s.node_id}/${s.field}/${i}`, label: seriesLabel(s, multi), color: i, points: (qs[i]?.data?.points ?? []) as XYTrace['points'] }))
  if (!traces.some((t) => t.points.length)) return <Empty title="Sin pares en este rango">Ninguna observación del rango trae los dos campos con un número.</Empty>
  const d0 = qs[0]?.data
  const yUnits = new Set(qs.map((q) => q.data?.y.unit ?? null))
  const reduced = qs.filter((q) => q.data?.reduced)
  const incomplete = qs.reduce((a, q) => a + (q.data?.incomplete ?? 0), 0)
  return (
    <div className="stack">
      {yUnits.size > 1 && <Notice tone="warn">Las series del eje Y tienen unidades distintas ({[...yUnits].map((u) => u ?? 'sin unidad').join(', ')}). Compara solo magnitudes iguales en un mismo eje.</Notice>}
      <PlotXY
        traces={traces}
        xLabel={`${x}${d0?.x.unit ? ` (${d0.x.unit})` : ''}`}
        yLabel={`${series[0]!.field}${d0?.y.unit ? ` (${d0.y.unit})` : ''}`}
        digits={digitsFor(d0?.y.unit)}
        onSelect={(p, t) => onSelect?.({ observationId: p[4], nodeId: series[traces.indexOf(t)]!.node_id })}
      />
      <div className="legend">
        {traces.map((t) => <span key={t.key}><i className="swatch swatch--dot" style={{ background: `var(--series-${(t.color % 6) + 1})` }} />{t.label}</span>)}
      </div>
      {spec.series.length > 3 && <Notice tone="warn">Una dispersión muestra como máximo tres series a la vez para que sus colores se distingan; se omiten las demás.</Notice>}
      {reduced.length > 0 && <Notice>Hay {int(reduced.reduce((a, q) => a + (q.data?.total_pairs ?? 0), 0))} pares: se muestra una observación real por celda de una rejilla de {reduced[0]!.data!.grid}×{reduced[0]!.data!.grid}. Los puntos algo mayores representan a varias; al pasar el cursor se ve cuántas.</Notice>}
      {incomplete > 0 && <Notice tone="warn">{int(incomplete)} observaciones del rango no traen los dos campos con un número y no se dibujan.</Notice>}
    </div>
  )
}
