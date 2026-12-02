import { useState, type ReactNode } from 'react'
import { classificationHelp, classificationLabel, healthLabel, known, severityLabel, timeQualityLabel } from '../lib/labels'
import { ago, int, utc } from '../lib/format'
import { Icon } from './Icon'

/** La identidad de una observación, siempre en el mismo orden y con su notación de tupla. */
export function Identity({ node, boot, seq, showNode = true }: { node?: string | null; boot: number | null | undefined; seq: number | null | undefined; showNode?: boolean }) {
  return (
    <span className="identity" title="(nodo, arranque, secuencia)">
      <span className="paren">(</span>
      {showNode && node && (
        <>
          <span>{node}</span>
          <span className="sep">,</span>
        </>
      )}
      <span>{boot ?? '—'}</span>
      <span className="sep">,</span>
      <span>{seq ?? '—'}</span>
      <span className="paren">)</span>
    </span>
  )
}

// La API declara estos campos como texto. Un valor que la interfaz no conoce se muestra tal cual,
// con su código, en lugar de ocultarlo o traducirlo a ciegas.
function Unknown({ code }: { code: string }) {
  return <span className="chip" title="Valor que esta versión de la interfaz no reconoce">{code}</span>
}

const healthTone: Record<keyof typeof healthLabel, string> = { receiving: 'chip--ok', late: 'chip--warn', silent: 'chip--bad', never: 'chip--muted', retired: 'chip--muted' }
export function HealthChip({ status }: { status: string }) {
  if (!known(healthLabel, status)) return <Unknown code={status} />
  return <span className={`chip ${healthTone[status]}`}>{healthLabel[status]}</span>
}

const classTone: Record<keyof typeof classificationLabel, string> = { NEW: 'chip--muted', GAP: 'chip--warn', OUT_OF_ORDER: 'chip--cool', DUPLICATED: '', IDENTITY_CONFLICT: 'chip--bad' }
export function ClassChip({ c }: { c: string | null | undefined }) {
  if (!c) return <span className="chip chip--bad">Rechazado</span>
  if (!known(classificationLabel, c)) return <Unknown code={c} />
  return (
    <span className={`chip ${classTone[c]}`} title={classificationHelp[c]}>
      {classificationLabel[c]}
    </span>
  )
}

const sevTone: Record<keyof typeof severityLabel, string> = { INFO: 'chip--muted', WARNING: 'chip--warn', CRITICAL: 'chip--bad' }
export function SeverityChip({ s }: { s: string }) {
  if (!known(severityLabel, s)) return <Unknown code={s} />
  return <span className={`chip ${sevTone[s]}`}>{severityLabel[s]}</span>
}

const tqTone: Record<keyof typeof timeQualityLabel, string> = { SYNCED: 'chip--muted', UNSYNCED: 'chip--warn', NO_DEVICE_TIME: 'chip--bad' }
export function TimeQualityChip({ q }: { q: string | null | undefined }) {
  if (!q) return <span className="muted">—</span>
  if (!known(timeQualityLabel, q)) return <Unknown code={q} />
  return <span className={`chip ${tqTone[q]}`}>{timeQualityLabel[q]}</span>
}

/** Un instante: UTC con milisegundos en la fuente de medida, y la distancia al presente. */
export function When({ iso, rel = false }: { iso: string | null | undefined; rel?: boolean }) {
  if (!iso) return <span className="muted">—</span>
  return (
    <span title={`${utc(iso)} (${new Date(iso).toLocaleString('es-CL')} hora local)`}>
      {rel ? <span>{ago(iso)}</span> : <time className="m" dateTime={iso}>{utc(iso)}</time>}
    </span>
  )
}

export function Count({ n, tone }: { n: number | null | undefined; tone?: 'bad' | 'warn' }) {
  if (!n) return <span className="m zero">0</span>
  return <span className={`m ${tone === 'bad' ? 'bad' : tone === 'warn' ? 'amber' : ''}`}>{int(n)}</span>
}

export function Figure({ label, value, unit, tone }: { label: string; value: ReactNode; unit?: string; tone?: 'bad' | 'warn' }) {
  return (
    <div className={tone ? `is-${tone}` : undefined}>
      <dt>{label}</dt>
      <dd>
        {value}
        {unit && <small>{unit}</small>}
      </dd>
    </div>
  )
}

export function CopyButton({ text, label = 'Copiar' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  return (
    <button
      type="button"
      className="btn btn--sm btn--quiet"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
          setDone(true)
          setTimeout(() => setDone(false), 1600)
        } catch {
          /* sin permiso de portapapeles: el texto sigue visible para copiarlo a mano */
        }
      }}
      aria-live="polite"
    >
      <Icon name={done ? 'check' : 'copy'} />
      {done ? 'Copiado' : label}
    </button>
  )
}
