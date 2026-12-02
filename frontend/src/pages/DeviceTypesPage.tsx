import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../api/endpoints'
import type { DeviceType } from '../api/types'
import { useCanWrite } from '../auth/AuthProvider'
import { CopyButton } from '../components/Bits'
import { Icon } from '../components/Icon'
import { Empty, ErrorState, SkeletonRows } from '../components/States'
import { shortHash, utc } from '../lib/format'

export function DeviceTypesPage() {
  const canWrite = useCanWrite()
  const q = useQuery({ queryKey: ['device-types'], queryFn: api.deviceTypes })
  const groups = new Map<string, DeviceType[]>()
  for (const t of q.data ?? []) groups.set(t.device_type_id, [...(groups.get(t.device_type_id) ?? []), t])

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Tipos de dispositivo</h1>
          <p>El esquema que debe cumplir el objeto <span className="m ink-2">data</span> de cada nodo. Una versión publicada no se edita: para cambiar el esquema se publica la siguiente.</p>
        </div>
        {canWrite && <Link className="btn btn--primary" to="/tipos/nuevo"><Icon name="plus" />Publicar tipo</Link>}
      </div>
      {q.isLoading ? (
        <SkeletonRows rows={3} cols={5} />
      ) : q.isError ? (
        <ErrorState error={q.error} retry={() => void q.refetch()} />
      ) : groups.size === 0 ? (
        <Empty title="Aún no hay tipos publicados" action={canWrite ? <Link className="btn btn--primary" to="/tipos/nuevo">Publicar el primero</Link> : undefined}>Sin un tipo de dispositivo no se pueden registrar nodos.</Empty>
      ) : (
        <div className="stack">
          {[...groups.entries()].map(([id, versions]) => (
            <section key={id} className="panel" aria-labelledby={`t-${id}`}>
              <div className="panel-head">
                <h2 id={`t-${id}`} className="mono-id">{id}</h2>
                {canWrite && <Link className="btn btn--sm" to={`/tipos/nuevo?de=${id}`}>Publicar versión {Math.max(...versions.map((v) => v.version)) + 1}</Link>}
              </div>
              {versions.map((v) => (
                <div key={v.version} className="panel-body" style={{ borderBottom: '1px solid var(--color-rule)' }}>
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <div className="flex flex-wrap items-baseline gap-3">
                      <h3>Versión <span className="m">{v.version}</span></h3>
                      <span className="muted small">{v.node_count ?? 0} nodo{v.node_count === 1 ? '' : 's'}</span>
                    </div>
                    <span className="m muted small">publicada {utc(v.created_at, false)}</span>
                  </div>
                  {v.description && <p className="ink-2" style={{ marginTop: 6 }}>{v.description}</p>}
                  <div className="flex flex-wrap items-center gap-2 small" style={{ marginTop: 8 }}>
                    <span className="muted">SHA-256 del esquema</span>
                    <span className="m" title={v.schema_sha256}>{shortHash(v.schema_sha256, 16)}</span>
                    <CopyButton text={v.schema_sha256} />
                  </div>
                  <details style={{ marginTop: 8 }}>
                    <summary className="link small" style={{ cursor: 'pointer', width: 'fit-content' }}>Ver el esquema</summary>
                    <div className="panel" style={{ marginTop: 10, overflow: 'hidden' }}>
                      <pre className="code" style={{ borderTop: 0 }}>{JSON.stringify(v.data_schema, null, 2)}</pre>
                    </div>
                  </details>
                </div>
              ))}
            </section>
          ))}
        </div>
      )}
    </div>
  )
}
