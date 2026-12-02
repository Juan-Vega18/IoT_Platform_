import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../../api/endpoints'
import type { BootIntegrity, Node } from '../../api/types'
import { Count, Figure } from '../../components/Bits'
import { AuditTrail } from '../../components/Evidence'
import { SequenceTape, TapeLegend } from '../../components/SequenceTape'
import { Empty, ErrorState, Notice, SkeletonBlock, SkeletonRows } from '../../components/States'
import { duration, int, utc } from '../../lib/format'

export function IntegrityTab({ node }: { node: Node }) {
  const rep = useQuery({ queryKey: ['integrity', node.node_id], queryFn: () => api.integrity(node.node_id), refetchInterval: 30_000 })
  const ev = useQuery({ queryKey: ['audit', node.node_id], queryFn: () => api.auditEvents({ node_id: node.node_id, limit: 100 }) })
  const r = rep.data
  return (
    <div className="stack">
      {rep.isLoading ? (
        <SkeletonBlock height={260} />
      ) : rep.isError || !r ? (
        <ErrorState error={rep.error} retry={() => void rep.refetch()} />
      ) : (
        <>
          <dl className="figures">
            <Figure label="Observaciones guardadas" value={int(r.totals.observed)} />
            <Figure label="Faltan hoy" value={int(r.totals.missing)} tone={r.totals.missing ? 'bad' : undefined} />
            <Figure label="Llegaron fuera de orden" value={int(r.totals.out_of_order)} />
            <Figure label="Duplicadas" value={int(r.totals.duplicates)} />
            <Figure label="Conflictos de identidad" value={int(r.totals.conflicts)} tone={r.totals.conflicts ? 'bad' : undefined} />
            <Figure label="Rechazadas" value={int(r.totals.rejected)} tone={r.totals.rejected ? 'warn' : undefined} />
            <Figure label="Arranques" value={int(r.totals.boots)} />
          </dl>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Arranques</h2>
                <p className="muted small">Cada cinta es un arranque, de la secuencia 0 a la última recibida. El eje es la secuencia, no el tiempo.</p>
              </div>
              <TapeLegend />
            </div>
            {r.boots.length === 0 ? (
              <div className="panel-body"><p className="muted">Sin arranques todavía.</p></div>
            ) : (
              [...r.boots].sort((a, b) => b.boot_counter - a.boot_counter).map((b) => <BootRow key={b.boot_counter} b={b} nodeId={node.node_id} />)
            )}
          </div>

          {(r.receiver_outages ?? []).map((o) => (
            <Notice key={o.from}>
              El receptor <span className="m">{o.receiver_id}</span> estuvo desconectado del broker de <span className="m">{utc(o.from)}</span> a <span className="m">{o.to ? utc(o.to) : 'ahora'}</span>
              {o.to ? ` (${duration(new Date(o.to).getTime() - new Date(o.from).getTime())})` : ''}. Con sesión persistente y QoS 1, lo publicado en esa ventana llegó al reconectar: verás más latencia, no huecos.
            </Notice>
          ))}
        </>
      )}

      <div className="panel">
        <div className="panel-head">
          <h2>Auditoría del nodo</h2>
          <span className="muted small">Solo inserción: estos eventos no se editan ni se borran.</span>
        </div>
        {ev.isLoading ? (
          <div className="panel-body"><SkeletonRows rows={4} cols={2} /></div>
        ) : ev.isError ? (
          <div className="panel-body"><ErrorState error={ev.error} retry={() => void ev.refetch()} /></div>
        ) : !ev.data?.items.length ? (
          <div className="panel-body"><Empty title="Sin eventos">Todavía no se ha registrado nada para este nodo.</Empty></div>
        ) : (
          <AuditTrail events={ev.data.items} />
        )}
      </div>
    </div>
  )
}

function BootRow({ b, nodeId }: { b: BootIntegrity; nodeId: string }) {
  const clean = b.missing_count === 0 && b.conflicts === 0
  return (
    <section className="panel-body" style={{ borderBottom: '1px solid var(--color-rule)' }} aria-label={`Arranque ${b.boot_counter}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2" style={{ marginBottom: 10 }}>
        <div className="flex flex-wrap items-baseline gap-3">
          <h3>Arranque <span className="m">{b.boot_counter}</span></h3>
          {b.boot_regression && <span className="chip chip--bad" title="Llegó un boot_counter menor que el máximo conocido">Regresión de arranque</span>}
          {clean && <span className="chip chip--ok">Completo</span>}
          <span className="muted small">Firmware <span className="m">{b.firmware ?? '—'}</span>, reinicio por <span className="m">{b.reset_reason ?? '—'}</span></span>
        </div>
        <span className="muted small m">{utc(b.started_at, false)} a {utc(b.last_received_at, false)}</span>
      </div>
      <SequenceTape b={b} />
      <div className="flex flex-wrap gap-x-6 gap-y-1 small" style={{ marginTop: 10 }}>
        <span className="muted">Secuencias <span className="m ink-2">{b.first_sequence} a {int(b.last_sequence)}</span></span>
        <span className="muted">Guardadas <Count n={b.observed} /></span>
        <span className="muted">Faltan <Count n={b.missing_count} tone="bad" /></span>
        <span className="muted">Fuera de orden <Count n={b.out_of_order} /></span>
        <span className="muted">Duplicadas <Count n={b.duplicates} /></span>
        <span className="muted">Conflictos <Count n={b.conflicts} tone="bad" /></span>
      </div>
      {b.gaps.length > 0 && (
        <div className="tbl-wrap" style={{ marginTop: 12 }}>
          <table className="tbl">
            <thead>
              <tr><th>Faltan</th><th className="num">Cuántas</th><th>Detectado (UTC)</th><th /></tr>
            </thead>
            <tbody>
              {b.gaps.map((g) => (
                <tr key={g.first_missing}>
                  <td className="m">{g.first_missing === g.last_missing ? g.first_missing : `${g.first_missing} a ${g.last_missing}`}{g.first_missing === 0 && b.first_sequence > 0 ? <span className="muted"> (inicio del arranque)</span> : null}</td>
                  <td className="num m bad">{int(g.missing_count)}</td>
                  <td className="m cool">{g.detected_at ? utc(g.detected_at) : '—'}</td>
                  <td>{g.last_missing + 1 <= b.last_sequence && <Link className="link small" to={`/evidencia?nodo=${nodeId}&clase=GAP`}>Recepciones tras el hueco</Link>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
