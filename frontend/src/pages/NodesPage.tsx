import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api/endpoints'
import type { Node } from '../api/types'
import { useAuth, useCanWrite } from '../auth/AuthProvider'
import { Count, Figure, HealthChip, Identity, TimeQualityChip } from '../components/Bits'
import { Icon } from '../components/Icon'
import { Empty, ErrorState, SkeletonRows } from '../components/States'
import { ago, duration, int, utc } from '../lib/format'

const filters = [
  { v: 'active', label: 'Activos' },
  { v: 'retired', label: 'De baja' },
  { v: 'all', label: 'Todos' },
] as const

export function NodesPage() {
  const { tenant } = useAuth()
  const canWrite = useCanWrite()
  const [sp, setSp] = useSearchParams()
  const status = (sp.get('estado') ?? 'active') as 'active' | 'retired' | 'all'
  const text = sp.get('q') ?? ''
  const nav = useNavigate()
  const q = useQuery({
    queryKey: ['nodes', tenant?.tenant_id],
    queryFn: () => api.nodes(tenant!.tenant_id, 'all'),
    enabled: !!tenant,
    refetchInterval: 10_000,
  })
  const all = q.data ?? []
  const active = all.filter((n) => n.status === 'active')
  const list = all
    .filter((n) => status === 'all' || n.status === status)
    .filter((n) => !text || `${n.node_id} ${n.alias ?? ''}`.toLowerCase().includes(text.toLowerCase()))
  const set = (k: string, v: string | null) => {
    const next = new URLSearchParams(sp)
    if (v) next.set(k, v)
    else next.delete(k)
    setSp(next, { replace: true })
  }
  const count = (s: Node['health']['status']) => active.filter((n) => n.health.status === s).length
  const missing = active.reduce((a, n) => a + n.health.missing_now, 0)
  const conflicts = active.reduce((a, n) => a + n.health.conflicts_total, 0)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Nodos</h1>
          <p>{tenant?.name}. Estado calculado a partir de la última recepción y del periodo que declara cada nodo.</p>
        </div>
        {canWrite && (
          <Link className="btn btn--primary" to="/nodos/nuevo">
            <Icon name="plus" />
            Registrar nodo
          </Link>
        )}
      </div>

      {q.isSuccess && active.length > 0 && (
        <dl className="figures" style={{ marginBottom: 20 }}>
          <Figure label="Activos" value={int(active.length)} />
          <Figure label="Recibiendo" value={int(count('receiving'))} />
          <Figure label="Atrasados o en silencio" value={int(count('late') + count('silent'))} tone={count('late') + count('silent') ? 'warn' : undefined} />
          <Figure label="Secuencias que faltan hoy" value={int(missing)} tone={missing ? 'bad' : undefined} />
          <Figure label="Conflictos de identidad" value={int(conflicts)} tone={conflicts ? 'bad' : undefined} />
        </dl>
      )}

      <div className="toolbar" style={{ marginBottom: 12 }}>
        <div className="seg" role="group" aria-label="Filtrar por estado">
          {filters.map((f) => (
            <button key={f.v} type="button" aria-pressed={status === f.v} onClick={() => set('estado', f.v === 'active' ? null : f.v)}>
              {f.label}
            </button>
          ))}
        </div>
        <label style={{ flex: '1 1 220px', maxWidth: 320 }}>
          <span className="sr-only">Buscar nodo</span>
          <input className="input" type="search" placeholder="Buscar por identificador o alias" value={text} onChange={(e) => set('q', e.target.value || null)} />
        </label>
        {q.isFetching && !q.isLoading && <span className="muted small" aria-live="polite">Actualizando…</span>}
      </div>

      {q.isLoading ? (
        <SkeletonRows rows={6} cols={9} />
      ) : q.isError ? (
        <ErrorState error={q.error} retry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        all.length === 0 ? (
          <Empty title="Aún no hay nodos en este tenant" action={canWrite ? <Link className="btn btn--primary" to="/nodos/nuevo">Registrar el primero</Link> : undefined}>
            Un nodo registrado recibe su topic y sus credenciales MQTT. Sus datos aparecen aquí en cuanto el worker guarda la primera observación.
          </Empty>
        ) : (
          <Empty title="Ningún nodo coincide">Prueba con otro filtro o borra la búsqueda.</Empty>
        )
      ) : (
        <>
          <div className="tbl-wrap only-wide">
            <table className="tbl">
              <thead>
                <tr>
                  <th>Nodo</th>
                  <th>Estado</th>
                  <th>Última recepción</th>
                  <th>Última identidad</th>
                  <th className="num">Recibidas 24 h</th>
                  <th className="num">Faltan hoy</th>
                  <th className="num">Duplicadas 24 h</th>
                  <th className="num">Conflictos</th>
                  <th className="num">Rechazos 24 h</th>
                  <th>Reloj del nodo</th>
                </tr>
              </thead>
              <tbody>
                {list.map((n) => (
                  <tr key={n.node_id} data-href className={n.status === 'retired' ? 'is-retired' : undefined} onClick={(e) => { if (!(e.target as HTMLElement).closest('a')) nav(`/nodos/${n.node_id}`) }}>
                    <td>
                      <Link className="row-link m" to={`/nodos/${n.node_id}`}>{n.node_id}</Link>
                      <div className="muted xs">{n.alias ?? 'Sin alias'}, {n.device_type_id} v{n.device_type_version}</div>
                    </td>
                    <td><HealthChip status={n.health.status} /></td>
                    <td title={n.state ? utc(n.state.last_seen_at) : undefined}>
                      {n.state ? ago(n.state.last_seen_at) : <span className="muted">nunca</span>}
                      {n.health.expected_period_ms && <div className="muted xs">cada {duration(n.health.expected_period_ms)}</div>}
                    </td>
                    <td>{n.state ? <Identity boot={n.state.last_boot_counter} seq={n.state.last_sample_sequence} showNode={false} /> : <span className="muted">—</span>}</td>
                    <td className="num"><Count n={n.health.received_24h} /></td>
                    <td className="num"><Count n={n.health.missing_now} tone="bad" /></td>
                    <td className="num"><Count n={n.health.duplicates_24h} /></td>
                    <td className="num"><Count n={n.health.conflicts_total} tone="bad" /></td>
                    <td className="num"><Count n={n.health.rejected_24h} tone="warn" /></td>
                    <td><TimeQualityChip q={n.health.time_quality_last} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ul className="rows only-narrow">
            {list.map((n) => (
              <li key={n.node_id}>
                <Link to={`/nodos/${n.node_id}`}>
                  <div className="line">
                    <span className="m">{n.node_id}</span>
                    <HealthChip status={n.health.status} />
                  </div>
                  <div className="meta">
                    <span>{n.alias ?? 'Sin alias'}</span>
                    <span>{n.state ? ago(n.state.last_seen_at) : 'nunca'}</span>
                    {n.state && <Identity boot={n.state.last_boot_counter} seq={n.state.last_sample_sequence} showNode={false} />}
                  </div>
                  {(n.health.missing_now > 0 || n.health.conflicts_total > 0) && (
                    <div className="meta">
                      {n.health.missing_now > 0 && <span className="bad">Faltan {int(n.health.missing_now)}</span>}
                      {n.health.conflicts_total > 0 && <span className="bad">{int(n.health.conflicts_total)} conflicto{n.health.conflicts_total > 1 ? 's' : ''}</span>}
                    </div>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
