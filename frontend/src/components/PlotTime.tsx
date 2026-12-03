import { useEffect, useMemo, useRef, useState } from 'react'
import uPlot from 'uplot'
import 'uplot/dist/uPlot.min.css'
import { num, utcMs, int } from '../lib/format'
import { seriesVar } from '../lib/chartSpec'
import { Identity } from './Bits'

/** Punto de una traza: una observación real (id > 0) o una ventana agregada (agg). */
export type Pt = {
  x: number
  y: number | null
  boot?: number
  seq?: number
  id?: number
  agg?: { n: number; nNumeric: number; end: number; min: number | null; max: number | null }
}
export type Trace = {
  key: string
  label: string
  color: number
  points: Pt[]
  /** Banda mínimo-máximo alineada con points (agregación por ventana). */
  band?: boolean
  dashed?: boolean
  /** Traza derivada (media móvil): no es evidencia, no se selecciona. */
  derived?: boolean
}
export type GapBand = { color: number; from: number | null; to: number | null; label: string }
export type BootLine = { t: number; label: string; boot?: number }
export type MarkPt = { t: number; y: number | null; kind: 'DUPLICATED' | 'IDENTITY_CONFLICT' | 'OUT_OF_ORDER'; color: number; label: string }
export type HLine = { value: number; label: string; kind: 'upper' | 'lower' }

type Props = {
  traces: Trace[]
  unit?: string | null
  digits?: number
  gaps?: GapBand[]
  boots?: BootLine[]
  marks?: MarkPt[]
  thresholds?: HLine[]
  height?: number
  timeLabel?: string
  onSelect?: (p: Pt, trace: Trace) => void
  /** Rango fijo del eje X (ms); si no, se ajusta a los datos. */
  xRange?: [number, number]
}

function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}
function resolveColor(i: number) {
  return cssVar(`--series-${(i % 6) + 1}`) || '#338ced'
}

function useThemeVersion() {
  const [v, setV] = useState(0)
  useEffect(() => {
    const mo = new MutationObserver(() => setV((x) => x + 1))
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    const mq = window.matchMedia('(prefers-color-scheme: light)')
    const on = () => setV((x) => x + 1)
    mq.addEventListener('change', on)
    return () => {
      mo.disconnect()
      mq.removeEventListener('change', on)
    }
  }, [])
  return v
}

export const markLabel: Record<MarkPt['kind'], string> = {
  DUPLICATED: 'Llegó repetida',
  IDENTITY_CONFLICT: 'Conflicto de identidad',
  OUT_OF_ORDER: 'Llegó fuera de orden',
}

/**
 * Varias series en el tiempo, con UN solo eje Y (todas en la misma unidad). Cada punto conserva
 * su identidad; huecos de secuencia en franja, arranques en línea discontinua, recepciones
 * repetidas/en conflicto/fuera de orden como símbolos y umbrales como líneas ámbar.
 */
export function PlotTime({ traces, unit, digits = 2, gaps = [], boots = [], marks = [], thresholds = [], height, timeLabel = 'recepción en el servidor', onSelect, xRange }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const [hover, setHover] = useState<number | null>(null)
  const themeV = useThemeVersion()
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect

  // Alinea todas las trazas en un eje X común. Las celdas que una traza no tiene quedan
  // `undefined` (uPlot las salta sin cortar la línea); un null real del nodo corta la línea.
  const { data, index, bandCols } = useMemo(() => {
    const xs = [...new Set(traces.flatMap((t) => t.points.map((p) => p.x)))].sort((a, b) => a - b)
    const pos = new Map(xs.map((x, i) => [x, i]))
    const cols: (number | null | undefined)[][] = []
    const index: (Pt | undefined)[][] = []
    const bandCols: { lo: number; hi: number; color: number }[] = []
    for (const t of traces) {
      const col = new Array<number | null | undefined>(xs.length).fill(undefined)
      const idx = new Array<Pt | undefined>(xs.length).fill(undefined)
      for (const p of t.points) {
        const i = pos.get(p.x)!
        col[i] = p.y
        idx[i] = p
      }
      cols.push(col)
      index.push(idx)
    }
    for (const [ti, t] of traces.entries()) {
      if (!t.band) continue
      const lo = new Array<number | null | undefined>(xs.length).fill(undefined)
      const hi = new Array<number | null | undefined>(xs.length).fill(undefined)
      for (const p of t.points) {
        const i = pos.get(p.x)!
        lo[i] = p.agg?.min ?? null
        hi[i] = p.agg?.max ?? null
      }
      bandCols.push({ lo: cols.length + 1, hi: cols.length + 2, color: ti })
      cols.push(lo, hi)
    }
    return { data: [xs, ...cols] as unknown as uPlot.AlignedData, index, bandCols }
  }, [traces])

  useEffect(() => {
    const el = host.current
    if (!el) return
    const c = {
      muted: cssVar('--color-muted'),
      rule: cssVar('--color-rule'),
      bad: cssVar('--color-bad'),
      badSoft: cssVar('--color-bad-soft'),
      accent: cssVar('--color-accent'),
      cool: cssVar('--color-cool'),
      paper: cssVar('--color-paper-2'),
      mono: cssVar('--font-outlier') || 'monospace',
    }
    const font = `12px ${c.mono}`
    const h = () => height ?? Math.max(260, Math.min(420, Math.round(el.clientWidth * 0.4)))
    const dpr = devicePixelRatio
    const series: uPlot.Series[] = [{}]
    // Con una media móvil encima, la serie medida se atenúa para que la derivada se lea.
    const hasDerived = new Set(traces.filter((t) => t.derived).map((t) => t.color))
    for (const t of traces) {
      const col = resolveColor(t.color)
      const stroke = !t.derived && hasDerived.has(t.color) ? `${col}70` : col
      series.push({
        label: t.label,
        stroke,
        width: t.derived ? 2.5 : 2,
        dash: t.dashed ? [6, 4] : undefined,
        spanGaps: false,
        points: {
          show: (u) => !t.derived && (u.series[0]!.idxs ? u.series[0]!.idxs[1] - u.series[0]!.idxs[0] < 200 : false),
          size: 5,
          fill: col,
          stroke: col,
        },
      })
    }
    for (const b of bandCols) {
      series.push({ stroke: 'transparent', width: 0, points: { show: false }, spanGaps: false })
      series.push({ stroke: 'transparent', width: 0, points: { show: false }, spanGaps: false })
      void b
    }
    const bands: uPlot.Band[] = bandCols.map((b) => ({
      series: [b.hi, b.lo] as [number, number],
      fill: `${resolveColor(b.color)}38`, // hex + alfa: el canvas no entiende color-mix
    }))

    const opts: uPlot.Options = {
      width: el.clientWidth,
      height: h(),
      ms: 1,
      tzDate: (ts) => uPlot.tzDate(new Date(ts), 'Etc/UTC'),
      legend: { show: false },
      cursor: { points: { size: 8 }, drag: { x: true, y: false, setScale: true }, focus: { prox: 24 } },
      focus: { alpha: 0.35 },
      scales: { x: { time: true, ...(xRange ? { range: () => xRange } : {}) }, y: { auto: true } },
      bands,
      axes: [
        {
          stroke: c.muted, font, size: 46, space: 72, grid: { stroke: c.rule, width: 1 }, ticks: { stroke: c.rule, width: 1, size: 4 },
          values: (_u, splits) => {
            let prevDay = ''
            return splits.map((v) => {
              const iso = new Date(v).toISOString()
              const day = iso.slice(5, 10)
              const hm = iso.slice(11, 19).replace(/:00$/, '')
              const out = day !== prevDay ? `${hm}\n${day}` : hm
              prevDay = day
              return out
            })
          },
        },
        { stroke: c.muted, font, size: 64, grid: { stroke: c.rule, width: 1 }, ticks: { show: false }, values: (_u, s) => s.map((v) => num(v, digits > 2 ? 2 : digits)) },
      ],
      series,
      hooks: {
        drawClear: [
          (u) => {
            const ctx = u.ctx
            ctx.save()
            for (const g of gaps) {
              const t0 = g.from ?? g.to
              const t1 = g.to ?? g.from
              if (t0 === null || t1 === null) continue
              const x0 = u.valToPos(t0, 'x', true)
              const x1 = u.valToPos(t1, 'x', true)
              if (x1 < u.bbox.left || x0 > u.bbox.left + u.bbox.width) continue
              const a = Math.max(u.bbox.left, x0)
              const w = Math.max(2, Math.min(u.bbox.left + u.bbox.width, x1) - a)
              ctx.fillStyle = c.badSoft
              ctx.fillRect(a, u.bbox.top, w, u.bbox.height)
              ctx.fillStyle = c.bad
              ctx.fillRect(a, u.bbox.top, w, 3 * dpr)
            }
            ctx.restore()
          },
        ],
        draw: [
          (u) => {
            const ctx = u.ctx
            ctx.save()
            ctx.font = `${11 * dpr}px ${c.mono}`
            ctx.textBaseline = 'top'
            ctx.textAlign = 'left' // uPlot deja la alineación de su último eje
            const right = u.bbox.left + u.bbox.width
            const placed: [number, number, number][] = [] // [x0, x1, fila] de etiquetas ya dibujadas
            // Arranques de varios nodos en el mismo píxel: una línea y una etiqueta que los cuenta.
            const lines: { x: number; items: BootLine[] }[] = []
            for (const b of boots) {
              const x = Math.round(u.valToPos(b.t, 'x', true))
              if (x < u.bbox.left || x > right) continue
              const g = lines.find((l) => Math.abs(l.x - x) <= 3 * dpr)
              if (g) g.items.push(b)
              else lines.push({ x, items: [b] })
            }
            for (const { x, items } of lines) {
              const counters = [...new Set(items.map((i) => i.boot))]
              const label = items.length === 1 ? items[0]!.label : `${items.length} nodos · arranque ${counters.length === 1 && counters[0] !== undefined ? counters[0] : counters.join('/')}`
              ctx.strokeStyle = c.muted
              ctx.setLineDash([3 * dpr, 3 * dpr])
              ctx.lineWidth = dpr
              ctx.beginPath()
              ctx.moveTo(x + 0.5, u.bbox.top)
              ctx.lineTo(x + 0.5, u.bbox.top + u.bbox.height)
              ctx.stroke()
              ctx.fillStyle = c.muted
              const tw = ctx.measureText(label).width
              const lx = x + 5 * dpr + tw < right ? x + 5 * dpr : x - 5 * dpr - tw
              const x0 = Math.max(u.bbox.left + 4 * dpr, lx)
              const x1 = x0 + tw + 6 * dpr
              let row = 0
              while (placed.some(([a, z, r]) => r === row && x0 < z && x1 > a)) row++
              placed.push([x0, x1, row])
              ctx.fillText(label, x0, u.bbox.top + u.bbox.height - (18 + row * 14) * dpr)
            }
            ctx.setLineDash([])
            // Umbrales: definidos por una persona → ámbar, discontinuos, con su etiqueta.
            for (const t of thresholds) {
              const y = Math.round(u.valToPos(t.value, 'y', true))
              if (y < u.bbox.top || y > u.bbox.top + u.bbox.height) continue
              ctx.strokeStyle = c.accent
              ctx.lineWidth = 1.5 * dpr
              ctx.setLineDash([8 * dpr, 4 * dpr])
              ctx.beginPath()
              ctx.moveTo(u.bbox.left, y + 0.5)
              ctx.lineTo(right, y + 0.5)
              ctx.stroke()
              ctx.setLineDash([])
              ctx.fillStyle = c.accent
              const label = `${t.kind === 'upper' ? '▲' : '▼'} ${t.label || num(t.value, digits)}`
              ctx.textBaseline = t.kind === 'upper' ? 'bottom' : 'top'
              ctx.fillText(label, right - ctx.measureText(label).width - 6 * dpr, t.kind === 'upper' ? y - 3 * dpr : y + 3 * dpr)
            }
            // Recepciones especiales: rombo hueco (repetida), aspa (conflicto), triángulo (fuera de orden).
            const yMin = u.scales.y?.min ?? 0
            for (const m of marks) {
              const x = u.valToPos(m.t, 'x', true)
              if (x < u.bbox.left || x > right) continue
              const y = m.y !== null ? u.valToPos(m.y, 'y', true) : u.valToPos(yMin, 'y', true) - 8 * dpr
              const s = 6 * dpr
              ctx.lineWidth = 2 * dpr
              ctx.strokeStyle = m.kind === 'IDENTITY_CONFLICT' ? c.bad : m.kind === 'DUPLICATED' ? c.accent : c.cool
              ctx.fillStyle = c.paper
              ctx.beginPath()
              if (m.kind === 'DUPLICATED') {
                ctx.moveTo(x, y - s); ctx.lineTo(x + s, y); ctx.lineTo(x, y + s); ctx.lineTo(x - s, y); ctx.closePath()
                ctx.fill(); ctx.stroke()
              } else if (m.kind === 'IDENTITY_CONFLICT') {
                ctx.moveTo(x - s, y - s); ctx.lineTo(x + s, y + s); ctx.moveTo(x + s, y - s); ctx.lineTo(x - s, y + s)
                ctx.stroke()
              } else {
                ctx.moveTo(x, y - s); ctx.lineTo(x + s, y + s); ctx.lineTo(x - s, y + s); ctx.closePath()
                ctx.fill(); ctx.stroke()
              }
            }
            ctx.restore()
          },
        ],
        setCursor: [(u) => setHover(u.cursor.idx ?? null)],
      },
    }
    const u = new uPlot(opts, data, el)
    const click = () => {
      const i = u.cursor.idx
      if (i === null || i === undefined) return
      // la traza más cercana al cursor que tenga una observación real en esa x
      const top = u.cursor.top ?? 0
      let best: { p: Pt; t: Trace; d: number } | null = null
      traces.forEach((t, ti) => {
        const p = index[ti]?.[i]
        if (!p || t.derived || p.y === null || !p.id) return
        const d = Math.abs(u.valToPos(p.y, 'y') - top)
        if (!best || d < best.d) best = { p, t, d }
      })
      const b = best as { p: Pt; t: Trace; d: number } | null
      if (b) onSelectRef.current?.(b.p, b.t)
    }
    u.over.addEventListener('click', click)
    u.over.setAttribute('title', 'Arrastra para ampliar; doble clic para ver todo; clic en un punto para abrir su observación')
    const ro = new ResizeObserver(() => u.setSize({ width: el.clientWidth, height: h() }))
    ro.observe(el)
    return () => {
      ro.disconnect()
      u.over.removeEventListener('click', click)
      u.destroy()
    }
  }, [data, index, bandCols, traces, gaps, boots, marks, thresholds, digits, height, xRange, themeV])

  const u = unit ? ` ${unit}` : ''
  const rows = hover !== null ? traces.map((t, ti) => ({ t, p: index[ti]?.[hover] })).filter((r) => r.p) : []
  const x = hover !== null ? (data[0] as number[])[hover] : undefined
  return (
    <div>
      <div className="readout" aria-live="polite" style={{ minHeight: 48, alignItems: 'start' }}>
        {rows.length && x !== undefined ? (
          <>
            <span className="m cool" style={{ flexBasis: '100%' }}>{utcMs(x)} <span className="muted small">({timeLabel})</span></span>
            {rows.map(({ t, p }) => (
              <span className="readout-row" key={t.key}>
                <i className="swatch" style={{ background: seriesVar(t.color) }} aria-hidden />
                <span className="small muted">{t.label}</span>
                <span className="m">{p!.y === null ? 'null' : `${num(p!.y, digits)}${u}`}</span>
                {p!.agg ? (
                  <span className="muted small">media de {int(p!.agg.nNumeric)} obs. hasta {utcMs(p!.agg.end).slice(11)}{p!.agg.min !== null ? `; mín ${num(p!.agg.min, digits)}, máx ${num(p!.agg.max, digits)}` : ''}</span>
                ) : p!.boot !== undefined && !t.derived ? (
                  <Identity boot={p!.boot} seq={p!.seq} showNode={false} />
                ) : t.derived ? <span className="muted small">derivada</span> : null}
              </span>
            ))}
          </>
        ) : (
          <span className="muted">Pasa el cursor para leer cada serie con su identidad; haz clic en un punto para abrir su observación.</span>
        )}
      </div>
      <div ref={host} className="chart" style={height ? { minHeight: height } : undefined} />
    </div>
  )
}
