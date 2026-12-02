const nf = new Intl.NumberFormat('es-CL')

export function int(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : nf.format(n)
}

export function num(n: number | null | undefined, digits = 2): string {
  if (n === null || n === undefined || Number.isNaN(n)) return '—'
  return n.toLocaleString('es-CL', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

/** Instante en UTC con milisegundos, como lo escribe un instrumento: 2026-12-02 18:00:01.004Z */
export function utc(iso: string | null | undefined, ms = true): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const s = d.toISOString().replace('T', ' ')
  return ms ? s : s.replace(/\.\d{3}Z$/, 'Z')
}

export function utcMs(t: number): string {
  return new Date(t).toISOString().replace('T', ' ')
}

/** Hora local de quien mira, para orientarse; siempre acompaña a un UTC, nunca lo sustituye. */
export function local(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('es-CL', { dateStyle: 'short', timeStyle: 'medium' })
}

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return 'nunca'
  const s = Math.round((now - new Date(iso).getTime()) / 1000)
  if (s < 0) return 'en el futuro'
  if (s < 60) return `hace ${s} s`
  const m = Math.round(s / 60)
  if (m < 60) return `hace ${m} min`
  const h = Math.round(m / 60)
  if (h < 48) return `hace ${h} h`
  return `hace ${Math.round(h / 24)} d`
}

export function duration(ms: number): string {
  if (ms < 1000) return `${ms} ms`
  const s = ms / 1000
  if (s < 120) return `${num(s, s < 10 ? 1 : 0)} s`
  const m = s / 60
  if (m < 120) return `${num(m, 0)} min`
  return `${num(m / 60, 1)} h`
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`
  return `${num(n / 1024, 1)} KiB`
}

export function shortHash(hex: string | null | undefined, n = 12): string {
  return hex ? hex.slice(0, n) : '—'
}
