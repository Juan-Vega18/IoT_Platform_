import { useQueries, useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/endpoints'
import type { Severity } from '../api/types'
import { useAuth } from '../auth/AuthProvider'
import { Count, HealthChip } from '../components/Bits'
import { AuditTrail } from '../components/Evidence'
import { SequenceTape, TapeLegend } from '../components/SequenceTape'
import { Empty, ErrorState, SkeletonBlock, SkeletonRows } from '../components/States'
import { severityLabel } from '../lib/labels'

export function IntegrityPage() {
  const { tenant } = useAuth()
  const [sp, setSp] = useSearchParams()
  const sev = (sp.get('severidad') ?? '') as Severity | ''
  const nodes = useQuery({ queryKey: ['nodes', tenant?.tenant_id], queryFn: () => api.nodes(tenant!.tenant_id, 'all'), enabled: !!tenant })
  const withData = (nodes.data ?? []).filter((n) => n.state)
  const reports = useQueries({ queries: withData.map((n) => ({ queryKey: ['integrity', n.node_id], queryFn: () => api.integrity(n.node_id) })) })
  const ev = useQuery({ queryKey: ['audit', 'all', sev], queryFn: () => api.auditEvents({ severity: sev || undefined, limit: 60 }) })

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Integridad</h1>
          <p>Qué falta, qué se repitió y qué se contradijo, por nodo y por arranque. Los huecos se cuentan por número de secuencia, no por tiempo.</p>
        </div>
      </div>

      <div className="stack">
        <div className="panel">
          <div className="panel-head">
            <h2>Arranque actual de cada nodo</h2>
            <TapeLegend />
          </div>
          {nodes.isLoading ? (
            <div className="panel-body"><SkeletonRows rows={5} cols={4} /></div>
          ) : nodes.isError ? (
            <div className="panel-body"><ErrorState error={nodes.error} retry={() => void nodes.refetch()} /></div>
          ) : withData.length === 0 ? (
            <div className="panel-body"><Empty title="Sin datos todavía">Cuando un nodo envíe su primera observación aparecerá aquí.</Empty></div>
          ) : (
            <div className="tbl-wrap" style={{ border: 0, borderRadius: 0 }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>Nodo</th>
                    <th>Estado</th>
                    <th style={{ minWidth: 260, width: '40%' }}>Arranque actual</th>
                    <th className="num">Arranques</th>
                    <th className="num">Faltan hoy</th>
                    <th className="num">Fuera de orden</th>
                    <th className="num">Duplicadas</th>
                    <th className="num">Conflictos</th>
                  </tr>
                </thead>
                <tbody>
                  {withData.map((n, i) => {
                    const r = reports[i]
                    // El arranque actual es el de mayor boot_counter; no se depende del orden de la respuesta.
                    const cur = r?.data?.boots.reduce<(typeof r.data.boots)[number] | undefined>((a, b) => (!a || b.boot_counter > a.boot_counter ? b : a), undefined)
                    return (
                      <tr key={n.node_id}>
                        <td><Link className="row-link m" to={`/nodos/${n.node_id}?vista=integridad`}>{n.node_id}</Link></td>
                        <td><HealthChip status={n.health.status} /></td>
                        <td style={{ whiteSpace: 'normal' }}>
                          {r?.isLoading ? <SkeletonBlock height={14} /> : cur ? (
                            <div className="flex items-center gap-3">
                              <span className="m muted" style={{ width: '3.5ch', textAlign: 'right' }}>{cur.boot_counter}</span>
                              <div style={{ flex: 1, minWidth: 160 }}><SequenceTape b={cur} /></div>
                            </div>
                          ) : <span className="muted">—</span>}
                        </td>
                        <td className="num"><Count n={r?.data?.totals.boots} /></td>
                        <td className="num"><Count n={r?.data?.totals.missing} tone="bad" /></td>
                        <td className="num"><Count n={r?.data?.totals.out_of_order} /></td>
                        <td className="num"><Count n={r?.data?.totals.duplicates} /></td>
                        <td className="num"><Count n={r?.data?.totals.conflicts} tone="bad" /></td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="panel">
          <div className="panel-head">
            <h2>Eventos de ingesta y administración</h2>
            <div className="seg" role="group" aria-label="Filtrar por severidad">
              {(['', 'CRITICAL', 'WARNING', 'INFO'] as const).map((s) => (
                <button key={s || 'all'} type="button" aria-pressed={sev === s} onClick={() => { const n = new URLSearchParams(sp); if (s) n.set('severidad', s); else n.delete('severidad'); setSp(n, { replace: true }) }}>
                  {s ? severityLabel[s] : 'Todos'}
                </button>
              ))}
            </div>
          </div>
          {ev.isLoading ? (
            <div className="panel-body"><SkeletonRows rows={5} cols={2} /></div>
          ) : ev.isError ? (
            <div className="panel-body"><ErrorState error={ev.error} retry={() => void ev.refetch()} /></div>
          ) : !ev.data?.items.length ? (
            <div className="panel-body"><Empty title="Sin eventos con esta severidad" /></div>
          ) : (
            <AuditTrail events={ev.data.items} showNode />
          )}
        </div>
      </div>
    </div>
  )
}
