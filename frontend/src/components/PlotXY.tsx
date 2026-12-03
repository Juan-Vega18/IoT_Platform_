import { useEffect, useRef, useState } from 'react'
import { int, num, utcMs } from '../lib/format'
import { niceTicks, seriesVar } from '../lib/chartSpec'
import { Identity } from './Bits'

/** [x, y, boot_counter, sample_sequence, observation_id, t_ms, observaciones_en_la_celda] */
export type XYPoint = [number, number, number, number, number, number, number]
export type XYTrace = { key: string; label: string; color: number; points: XYPoint[] }

function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

/**
 * Dispersión Y frente a X: cada punto es UNA observación real (X e Y salen de la misma). Un solo
 * eje por magnitud; como máximo tres nodos superpuestos (la paleta valida todos los pares).
 */
export function PlotXY({ traces, xLabel, yLabel, digits = 2, onSelect }: { traces: XYTrace[]; xLabel: string; yLabel: string; digits?: number; onSelect?: (p: XYPoint, t: XYTrace) => void }) {
  const wrap = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [hover, setHover] = useState<{ p: XYPoint; t: XYTrace } | null>(null)
  const [size, setSize] = useState({ w: 600, h: 380 })
  const geom = useRef<{ sx: (v: number) => number; sy: (v: number) => number } | null>(null)

  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      const w = el.clientWidth
      setSize({ w, h: Math.max(280, Math.min(460, Math.round(w * 0.6))) })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const cv = canvas.current
    if (!cv) return
    const dpr = devicePixelRatio
    cv.width = size.w * dpr
    cv.height = size.h * dpr
    cv.style.height = `${size.h}px`
    const ctx = cv.getContext('2d')!
    ctx.scale(dpr, dpr)
    const mono = cssVar('--font-outlier') || 'monospace'
    const muted = cssVar('--color-muted')
    const rule = cssVar('--color-rule')
    const pad = { l: 64, r: 14, t: 12, b: 44 }
    const all = traces.flatMap((t) => t.points)
    const xs = all.map((p) => p[0])
    const ys = all.map((p) => p[1])
    let [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
    if (x0 === x1) { x0 -= 1; x1 += 1 }
    if (y0 === y1) { y0 -= 1; y1 += 1 }
    const mx = (x1 - x0) * 0.04
    const my = (y1 - y0) * 0.06
    x0 -= mx; x1 += mx; y0 -= my; y1 += my
    const W = size.w - pad.l - pad.r
    const H = size.h - pad.t - pad.b
    const sx = (v: number) => pad.l + ((v - x0) / (x1 - x0)) * W
    const sy = (v: number) => pad.t + H - ((v - y0) / (y1 - y0)) * H
    geom.current = { sx, sy }
    ctx.clearRect(0, 0, size.w, size.h)
    ctx.font = `12px ${mono}`
    ctx.fillStyle = muted
    ctx.strokeStyle = rule
    ctx.lineWidth = 1
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    for (const v of niceTicks(x0, x1)) {
      const x = Math.round(sx(v)) + 0.5
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + H); ctx.stroke()
      ctx.fillText(num(v, digits > 2 ? 2 : digits), x, pad.t + H + 6)
    }
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    for (const v of niceTicks(y0, y1)) {
      const y = Math.round(sy(v)) + 0.5
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + W, y); ctx.stroke()
      ctx.fillText(num(v, digits > 2 ? 2 : digits), pad.l - 8, y)
    }
    ctx.textAlign = 'center'
    ctx.textBaseline = 'bottom'
    ctx.fillText(xLabel, pad.l + W / 2, size.h - 2)
    // Puntos: ≥ 8 px, anillo del color de la superficie para separar los solapados.
    const surface = cssVar('--color-paper-2')
    traces.forEach((t) => {
      const col = getComputedStyle(cv).getPropertyValue(`--series-${(t.color % 6) + 1}`).trim() || '#338ced'
      ctx.fillStyle = col
      ctx.strokeStyle = surface
      for (const p of t.points) {
        const r = p[6] > 1 ? 5 : 4
        ctx.beginPath()
        ctx.arc(sx(p[0]), sy(p[1]), r, 0, Math.PI * 2)
        ctx.fill()
        ctx.stroke()
      }
    })
  }, [traces, size, xLabel, digits])

  const find = (ev: React.MouseEvent) => {
    const g = geom.current
    const rect = canvas.current?.getBoundingClientRect()
    if (!g || !rect) return null
    const mx = ev.clientX - rect.left
    const my = ev.clientY - rect.top
    let best: { p: XYPoint; t: XYTrace; d: number } | null = null
    for (const t of traces) for (const p of t.points) {
      const d = (g.sx(p[0]) - mx) ** 2 + (g.sy(p[1]) - my) ** 2
      if (d < 144 && (!best || d < best.d)) best = { p, t, d }
    }
    return best
  }

  return (
    <div ref={wrap}>
      <div className="readout" aria-live="polite" style={{ minHeight: 48, alignItems: 'start' }}>
        {hover ? (
          <>
            <span className="readout-row"><i className="swatch swatch--dot" style={{ background: seriesVar(hover.t.color) }} aria-hidden /><span className="small muted">{hover.t.label}</span></span>
            <span className="m">X {num(hover.p[0], digits)}</span>
            <span className="m">Y {num(hover.p[1], digits)}</span>
            <Identity boot={hover.p[2]} seq={hover.p[3]} showNode={false} />
            <span className="m cool">{utcMs(hover.p[5])}</span>
            {hover.p[6] > 1 && <span className="muted small">representa {int(hover.p[6])} observaciones de su celda</span>}
          </>
        ) : (
          <span className="muted">Cada punto es una observación: X e Y salen del mismo mensaje. Pasa el cursor para leer su identidad.</span>
        )}
      </div>
      <div className="scatter">
        <span className="muted small" style={{ position: 'absolute', left: 0, top: -2 }}>{yLabel}</span>
        <canvas
          ref={canvas}
          role="img"
          aria-label={`Dispersión de ${yLabel} frente a ${xLabel}`}
          onMouseMove={(e) => { const b = find(e); setHover(b ? { p: b.p, t: b.t } : null) }}
          onMouseLeave={() => setHover(null)}
          onClick={(e) => { const b = find(e); if (b) onSelect?.(b.p, b.t) }}
        />
      </div>
    </div>
  )
}
