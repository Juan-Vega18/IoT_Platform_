import { useEffect, useMemo, useRef, useState } from 'react'
import uPlot from 'uplot'
import 'uplot/dist/uPlot.min.css'
import type { Series } from '../api/types'
import { num, utcMs } from '../lib/format'
import { Identity } from './Bits'

type Props = {
  series: Series
  digits?: number
  selectedId?: number | null
  onSelect?: (point: Series['points'][number]) => void
}

function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

/** Re-renderiza cuando cambia el tema (data-theme o preferencia del sistema). */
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

export function TimeSeriesChart({ series, digits = 2, selectedId, onSelect }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const plot = useRef<uPlot | null>(null)
  const [hover, setHover] = useState<number | null>(null)
  const themeV = useThemeVersion()
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect

  const data = useMemo<uPlot.AlignedData>(() => {
    const xs = series.points.map((p) => p[0])
    const ys = series.points.map((p) => p[1])
    return [xs, ys]
  }, [series])

  useEffect(() => {
    const el = host.current
    if (!el) return
    const c = {
      ink: cssVar('--color-ink-2'),
      muted: cssVar('--color-muted'),
      rule: cssVar('--color-rule'),
      cool: cssVar('--color-cool'),
      bad: cssVar('--color-bad'),
      badSoft: cssVar('--color-bad-soft'),
      accent: cssVar('--color-accent'),
      mono: cssVar('--font-outlier') || 'monospace',
    }
    const font = `12px ${c.mono}`
    const unit = series.field.unit ? ` ${series.field.unit}` : ''
    const gaps = series.gaps ?? []
    const boots = series.boots ?? []

    const opts: uPlot.Options = {
      width: el.clientWidth,
      height: Math.max(300, Math.min(440, Math.round(el.clientWidth * 0.42))),
      ms: 1,
      tzDate: (ts) => uPlot.tzDate(new Date(ts), 'Etc/UTC'),
      legend: { show: false },
      cursor: { points: { size: 7, fill: c.cool, stroke: c.cool }, drag: { x: true, y: false, setScale: true }, focus: { prox: 24 } },
      scales: { x: { time: true }, y: { auto: true } },
      axes: [
        {
          stroke: c.muted, font, size: 46, grid: { stroke: c.rule, width: 1 }, ticks: { stroke: c.rule, width: 1, size: 4 },
          // Siempre UTC y 24 h; la fecha solo cuando cambia el día.
          values: (_u, splits) => {
            let prevDay = ''
            return splits.map((v) => {
              const iso = new Date(v).toISOString()
              const day = iso.slice(5, 10)
              const hm = iso.slice(11, 16)
              const out = day !== prevDay ? `${hm}\n${day}` : hm
              prevDay = day
              return out
            })
          },
        },
        {
          stroke: c.muted, font, size: 64, grid: { stroke: c.rule, width: 1 }, ticks: { show: false },
          values: (_u, splits) => splits.map((v) => num(v, digits > 2 ? 2 : digits)),
        },
      ],
      series: [
        {},
        {
          label: series.field.path,
          stroke: c.cool,
          width: 1.25,
          spanGaps: false,
          points: { show: (u) => (u.series[0]!.idxs ? u.series[0]!.idxs[1] - u.series[0]!.idxs[0] < 240 : false), size: 4, fill: c.cool, stroke: c.cool },
        },
      ],
      hooks: {
        drawClear: [
          (u) => {
            // huecos actuales: franja roja tenue con borde; nunca se dibuja línea a través
            const ctx = u.ctx
            ctx.save()
            for (const g of gaps) {
              // una vecina sin instante (hueco al abrir el arranque o sin reloj): se marca solo en el borde conocido
              const t0 = g.from_t_ms ?? g.to_t_ms
              const t1 = g.to_t_ms ?? g.from_t_ms
              if (t0 === null || t1 === null) continue
              const x0 = u.valToPos(t0, 'x', true)
              const x1 = u.valToPos(t1, 'x', true)
              if (x1 < u.bbox.left || x0 > u.bbox.left + u.bbox.width) continue
              const a = Math.max(u.bbox.left, x0)
              const w = Math.max(2, Math.min(u.bbox.left + u.bbox.width, x1) - a)
              ctx.fillStyle = c.badSoft
              ctx.fillRect(a, u.bbox.top, w, u.bbox.height)
              ctx.fillStyle = c.bad
              ctx.fillRect(a, u.bbox.top, w, 3 * devicePixelRatio)
            }
            ctx.restore()
          },
        ],
        draw: [
          (u) => {
            const ctx = u.ctx
            ctx.save()
            ctx.font = `${11 * devicePixelRatio}px ${c.mono}`
            ctx.textBaseline = 'top'
            for (const b of boots) {
              const x = Math.round(u.valToPos(b.first_t_ms, 'x', true))
              if (x < u.bbox.left || x > u.bbox.left + u.bbox.width) continue
              ctx.strokeStyle = c.muted
              ctx.setLineDash([3 * devicePixelRatio, 3 * devicePixelRatio])
              ctx.lineWidth = devicePixelRatio
              ctx.beginPath()
              ctx.moveTo(x + 0.5, u.bbox.top)
              ctx.lineTo(x + 0.5, u.bbox.top + u.bbox.height)
              ctx.stroke()
              ctx.fillStyle = c.muted
              const label = `arranque ${b.boot_counter}`
              const tw = ctx.measureText(label).width
              const right = x + 5 * devicePixelRatio + tw < u.bbox.left + u.bbox.width
              ctx.fillText(label, right ? x + 5 * devicePixelRatio : x - 5 * devicePixelRatio - tw, u.bbox.top + 6 * devicePixelRatio)
            }
            ctx.restore()
          },
        ],
        setCursor: [(u) => setHover(u.cursor.idx ?? null)],
      },
    }
    const u = new uPlot(opts, data, el)
    plot.current = u
    const click = () => {
      const i = u.cursor.idx
      if (i !== null && i !== undefined) {
        const p = series.points[i]
        if (p) onSelectRef.current?.(p)
      }
    }
    u.over.addEventListener('click', click)
    u.over.setAttribute('title', `Arrastra para ampliar; doble clic para ver todo. Unidad:${unit || ' sin unidad'}`)
    const ro = new ResizeObserver(() => {
      const w = el.clientWidth
      u.setSize({ width: w, height: Math.max(300, Math.min(440, Math.round(w * 0.42))) })
    })
    ro.observe(el)
    return () => {
      ro.disconnect()
      u.over.removeEventListener('click', click)
      u.destroy()
      plot.current = null
    }
  }, [data, series, digits, themeV])

  const p = hover !== null ? series.points[hover] : selectedId ? series.points.find((x) => x[4] === selectedId) : undefined
  return (
    <div>
      <div className="readout" aria-live="polite">
        {p ? (
          <>
            <span className="m" style={{ fontSize: '1rem', color: p[1] === null ? 'var(--color-bad)' : undefined }}>
              {p[1] === null ? 'null (sin lectura válida)' : `${num(p[1], digits)} ${series.field.unit ?? ''}`}
            </span>
            <Identity boot={p[2]} seq={p[3]} showNode={false} />
            <span className="m cool">{utcMs(p[0])}</span>
            <span className="muted small">{series.time_basis === 'server' ? 'recepción en el servidor' : 'reloj del dispositivo'}</span>
          </>
        ) : (
          <span className="muted">Pasa el cursor por la serie para leer un punto; haz clic para abrir su observación.</span>
        )}
      </div>
      <div ref={host} className="chart" />
    </div>
  )
}
