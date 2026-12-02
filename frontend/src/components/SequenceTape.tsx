import type { BootIntegrity } from '../api/types'
import { int } from '../lib/format'

/**
 * La cinta de un arranque: el eje es la secuencia (no el tiempo), de 0 a la última recibida.
 * Lo que falta hoy se corta en rojo; lo que faltó y llegó después (BACKLOG) queda en un azul
 * más apagado; duplicados y conflictos son marcas finas. Nada se interpola.
 */
export function SequenceTape({ b, height }: { b: BootIntegrity; height?: number }) {
  const span = Math.max(1, b.last_sequence + 1)
  const pct = (s: number) => `${(s / span) * 100}%`
  const w = (a: number, z: number) => `${((z - a + 1) / span) * 100}%`
  const label = `Arranque ${b.boot_counter}: secuencias 0 a ${b.last_sequence}, ${b.missing_count} faltan, ${b.filled_gaps?.reduce((a, g) => a + g.missing_count, 0) ?? 0} llegaron tarde.`
  return (
    <div>
      <div className="tape" role="img" aria-label={label} style={height ? { height } : undefined}>
        {(b.filled_gaps ?? []).map((g) => (
          <span key={`f${g.first_missing}`} className="t-filled" style={{ left: pct(g.first_missing), width: w(g.first_missing, g.last_missing) }} title={`Llegó tarde (BACKLOG): ${g.first_missing}–${g.last_missing}`} />
        ))}
        {b.gaps.map((g) => (
          <span key={`g${g.first_missing}`} className="t-missing" style={{ left: pct(g.first_missing), width: w(g.first_missing, g.last_missing) }} title={`Faltan ${g.missing_count}: ${g.first_missing}–${g.last_missing}`} />
        ))}
      </div>
      <div className="tape-scale" aria-hidden="true">
        <span>0</span>
        <span>{int(b.last_sequence)}</span>
      </div>
    </div>
  )
}

export function TapeLegend() {
  return (
    <div className="legend">
      <span><i style={{ background: 'color-mix(in oklab, var(--color-cool) 38%, var(--color-paper-2))' }} />Recibido</span>
      <span><i style={{ background: 'var(--color-bad)' }} />Falta hoy</span>
      <span><i style={{ background: 'var(--color-paper-2)', boxShadow: 'inset 0 0 0 1.5px var(--color-cool)' }} />Faltó y llegó tarde</span>
    </div>
  )
}
