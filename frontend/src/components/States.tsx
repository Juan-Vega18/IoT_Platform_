import type { ReactNode } from 'react'
import { ApiError } from '../api/client'
import { Icon } from './Icon'

export function SkeletonRows({ rows = 6, cols = 6 }: { rows?: number; cols?: number }) {
  return (
    <div className="tbl-wrap" aria-busy="true" aria-label="Cargando">
      <table className="tbl">
        <tbody>
          {Array.from({ length: rows }, (_, r) => (
            <tr key={r}>
              {Array.from({ length: cols }, (_, c) => (
                <td key={c}>
                  <div className="skeleton" style={{ height: 12, width: c === 0 ? 120 : 40 + ((r * 7 + c * 13) % 50) }} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function SkeletonBlock({ height = 240 }: { height?: number }) {
  return <div className="skeleton" style={{ height }} aria-busy="true" aria-label="Cargando" />
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="panel state">
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  )
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const e = error instanceof ApiError ? error : null
  const offline = !e && error instanceof TypeError
  return (
    <div className="panel state state--error" role="alert">
      <h3>{offline ? 'No hay conexión con la API' : e?.problem.title ?? 'La consulta falló'}</h3>
      <p>
        {offline
          ? 'Revisa que la API esté en marcha y que VITE_API_BASE_URL apunte a ella.'
          : e?.problem.detail ?? (error instanceof Error ? error.message : 'Error desconocido.')}
        {e && <span className="m muted"> HTTP {e.status}</span>}
      </p>
      {retry && (
        <button className="btn btn--sm" onClick={retry}>
          Reintentar
        </button>
      )}
    </div>
  )
}

export function Notice({ tone = 'info', children }: { tone?: 'info' | 'warn' | 'bad' | 'ok'; children: ReactNode }) {
  const icon = tone === 'ok' ? 'check' : tone === 'info' ? 'info' : 'alert'
  return (
    <div className={`notice ${tone !== 'info' ? `notice--${tone}` : ''}`} role={tone === 'bad' ? 'alert' : undefined}>
      <Icon name={icon} />
      <div>{children}</div>
    </div>
  )
}
