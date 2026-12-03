// Lógica pura del constructor de gráficas, el explorador y el análisis en vivo (sin React),
// para poder probarla sin navegador.
import type { ChartSpec, SeriesRef } from '../api/analysis'

/** Paleta categórica validada (dataviz: 6 primeros pasos sin rojo ni verde, reservados a estado). */
export const SERIES_COUNT = 6
export const seriesVar = (i: number) => `var(--series-${(i % SERIES_COUNT) + 1})`

export const rangePresets = [
  { v: 900, label: '15 min' },
  { v: 3600, label: '1 h' },
  { v: 6 * 3600, label: '6 h' },
  { v: 24 * 3600, label: '24 h' },
  { v: 7 * 86400, label: '7 d' },
  { v: 30 * 86400, label: '30 d' },
] as const

export const windowPresets = [
  { v: 10, label: '10 s' },
  { v: 60, label: '1 min' },
  { v: 300, label: '5 min' },
  { v: 900, label: '15 min' },
  { v: 3600, label: '1 h' },
  { v: 86400, label: '1 d' },
] as const

export function defaultSpec(series: SeriesRef[] = []): ChartSpec {
  return {
    kind: 'time',
    series,
    x_field: null,
    time_basis: 'server',
    range: { mode: 'relative', last_seconds: 24 * 3600 },
    aggregation: { mode: 'none', window_seconds: null },
    thresholds: [],
    rolling_points: null,
    show_marks: true,
  }
}

/** Especificación en la URL (base64url de JSON): una gráfica sin guardar también se comparte. */
export function encodeSpec(spec: ChartSpec): string {
  const bytes = new TextEncoder().encode(JSON.stringify(spec))
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export function decodeSpec(s: string | null): ChartSpec | null {
  if (!s) return null
  try {
    const bin = atob(s.replace(/-/g, '+').replace(/_/g, '/'))
    const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0))
    const spec = JSON.parse(new TextDecoder().decode(bytes)) as ChartSpec
    if (!spec || !Array.isArray(spec.series)) return null
    return { ...defaultSpec(), ...spec }
  } catch {
    return null
  }
}

/** Rango efectivo [from, to) en ms. El relativo se ancla al minuto para que la caché sirva. */
export function resolveRange(spec: ChartSpec, now = Date.now()): { from: number; to: number } {
  const r = spec.range
  if (r && r.mode === 'absolute') return { from: Date.parse(r.from), to: Date.parse(r.to) }
  const last = r && r.mode === 'relative' ? r.last_seconds : 86400
  const to = Math.ceil(now / 60_000) * 60_000
  return { from: to - last * 1000, to }
}

/** Ventana de agregación sugerida: unas 300 ventanas en el rango, redondeada a un preset. */
export function suggestWindow(rangeMs: number): number {
  const target = rangeMs / 1000 / 300
  return windowPresets.find((w) => w.v >= target)?.v ?? 86400
}

/** Agrupa las series por unidad. Dos unidades distintas nunca comparten eje: van en paneles. */
export function groupByUnit<T extends { unit: string | null | undefined }>(items: T[]): { unit: string | null; items: T[] }[] {
  const out: { unit: string | null; items: T[] }[] = []
  for (const it of items) {
    const u = it.unit ?? null
    const g = out.find((x) => x.unit === u)
    if (g) g.items.push(it)
    else out.push({ unit: u, items: [it] })
  }
  return out
}

export type Stats = { n: number; mean: number | null; std: number | null; min: number | null; max: number | null; last: number | null }

/** Estadísticas de los últimos `window` valores numéricos (los null no cuentan, pero se informan aparte). */
export function rollingStats(values: (number | null)[], window: number): Stats {
  const nums: number[] = []
  for (let i = values.length - 1; i >= 0 && nums.length < window; i--) {
    const v = values[i]
    if (typeof v === 'number' && Number.isFinite(v)) nums.push(v)
  }
  const n = nums.length
  if (!n) return { n, mean: null, std: null, min: null, max: null, last: null }
  const mean = nums.reduce((a, b) => a + b, 0) / n
  const std = n > 1 ? Math.sqrt(nums.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1)) : null
  return { n, mean, std, min: Math.min(...nums), max: Math.max(...nums), last: nums[0] ?? null }
}

/** Media móvil de `window` puntos sobre una serie (null donde aún no hay `window` valores). */
export function movingAverage(values: (number | null)[], window: number): (number | null)[] {
  const out: (number | null)[] = []
  const buf: number[] = []
  let sum = 0
  for (const v of values) {
    if (typeof v === 'number' && Number.isFinite(v)) {
      buf.push(v)
      sum += v
      if (buf.length > window) sum -= buf.shift()!
    }
    out.push(buf.length >= window ? sum / buf.length : null)
  }
  return out
}

export type Threshold = { value: number; label: string; kind: 'upper' | 'lower' }

/** Umbrales que un valor cruza: por encima de un superior o por debajo de un inferior. */
export function crossed(value: number | null | undefined, thresholds: Threshold[]): Threshold[] {
  if (typeof value !== 'number') return []
  return thresholds.filter((t) => (t.kind === 'upper' ? value > t.value : value < t.value))
}

/**
 * Seguimiento de secuencias en vivo: dice cuántas secuencias faltan entre la última vista del
 * arranque y la nueva. Un número menor o igual es fuera de orden o repetido, nunca un hueco.
 */
export class SequenceTracker {
  private last = new Map<string, number>()
  observe(node: string, boot: number, seq: number): { missing: number; outOfOrder: boolean; newBoot: boolean } {
    const key = `${node}\u0000${boot}`
    const prev = this.last.get(key)
    const newBoot = prev === undefined && [...this.last.keys()].some((k) => k.startsWith(`${node}\u0000`))
    if (prev === undefined) {
      this.last.set(key, seq)
      return { missing: 0, outOfOrder: false, newBoot }
    }
    if (seq <= prev) return { missing: 0, outOfOrder: true, newBoot: false }
    this.last.set(key, seq)
    return { missing: seq - prev - 1, outOfOrder: false, newBoot: false }
  }
}

/** Lee una ruta con puntos dentro de un objeto JSON (p. ej. "env.temperature_c"). */
export function readPath(data: unknown, path: string): unknown {
  let cur: unknown = data
  for (const k of path.split('.')) {
    if (cur === null || typeof cur !== 'object') return undefined
    cur = (cur as Record<string, unknown>)[k]
  }
  return cur
}

/** Instante para un <input type="datetime-local"> en UTC (la plataforma siempre trabaja en UTC). */
export function toUtcInput(ms: number): string {
  return new Date(ms).toISOString().slice(0, 16)
}
export function fromUtcInput(s: string): number | null {
  if (!s) return null
  const t = Date.parse(`${s}:00Z`)
  return Number.isNaN(t) ? null : t
}

/** Marcas "bonitas" de un eje (1, 2, 5 × 10^k). */
export function niceTicks(lo: number, hi: number, count = 6): number[] {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return []
  if (lo === hi) return [lo]
  const raw = (hi - lo) / count
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag
  const out: number[] = []
  const dec = Math.max(0, -Math.floor(Math.log10(step)))
  for (let k = Math.ceil(lo / step - 1e-9); k * step <= hi + step * 1e-9; k++) out.push(Number((k * step).toFixed(dec)) || 0)
  return out
}

