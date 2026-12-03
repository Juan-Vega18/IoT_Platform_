import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../api/endpoints'
import { useCanWrite } from '../auth/AuthProvider'
import { Figure, HealthChip, Identity } from '../components/Bits'
import { ErrorState, Notice, SkeletonBlock } from '../components/States'
import { ago, duration, int, utc } from '../lib/format'
import { SeriesTab } from './node/SeriesTab'
import { IntegrityTab } from './node/IntegrityTab'
import { ReceptionsTab } from './node/ReceptionsTab'
import { ExportTab } from './node/ExportTab'

const tabs = [
  { v: 'serie', label: 'Serie temporal' },
  { v: 'integridad', label: 'Integridad' },
  { v: 'recepciones', label: 'Recepciones' },
  { v: 'exportar', label: 'Exportar' },
] as const

export function NodePage() {
  const { nodeId = '' } = useParams()
  const [sp] = useSearchParams()
  const tab = (sp.get('vista') ?? 'serie') as (typeof tabs)[number]['v']
  const q = useQuery({ queryKey: ['node', nodeId], queryFn: () => api.node(nodeId), refetchInterval: 10_000 })
  const n = q.data

  return (
    <div className="page">
      <p><Link className="link small" to="/nodos">Nodos</Link></p>
      {q.isLoading ? (
        <div style={{ marginTop: 12 }}><SkeletonBlock height={120} /></div>
      ) : q.isError || !n ? (
        <div style={{ marginTop: 12 }}><ErrorState error={q.error} retry={() => void q.refetch()} /></div>
      ) : (
        <>
          <div className="page-head" style={{ marginTop: 8, marginBottom: 18 }}>
            <div style={{ minWidth: 0 }}>
              <div className="flex flex-wrap items-center gap-3">
                <h1 className="mono-id">{n.node_id}</h1>
                <HealthChip status={n.health.status} />
              </div>
              <p>
                {n.alias ?? 'Sin alias'}. Tipo <span className="m ink-2">{n.device_type_id} v{n.device_type_version}</span>
                {n.health.expected_period_ms ? <>, una muestra cada {duration(n.health.expected_period_ms)}</> : null}. Publica en <span className="m ink-2">{n.topic}</span>.
              </p>
            </div>
            <div className="flex gap-2 flex-wrap items-start">
              <Link className="btn btn--sm" to={`/nodos/${n.node_id}/ficha`}>Ficha y conexión</Link>
              <RetireControl nodeId={n.node_id} retired={n.status === 'retired'} />
            </div>
          </div>

          {n.status === 'retired' && (
            <div style={{ marginBottom: 16 }}><Notice>Dado de baja el {utc(n.retired_at, false)}. Su evidencia se conserva; los mensajes nuevos se guardan como rechazados con el código NODE_RETIRED.</Notice></div>
          )}

          <dl className="figures" style={{ marginBottom: 20 }}>
            <Figure label="Última identidad" value={n.state ? <Identity boot={n.state.last_boot_counter} seq={n.state.last_sample_sequence} showNode={false} /> : '—'} />
            <Figure label="Última recepción" value={n.state ? ago(n.state.last_seen_at) : 'nunca'} />
            <Figure label="Recibidas 24 h" value={int(n.health.received_24h)} />
            <Figure label="Faltan hoy" value={int(n.health.missing_now)} tone={n.health.missing_now ? 'bad' : undefined} />
            <Figure label="Duplicadas 24 h" value={int(n.health.duplicates_24h)} />
            <Figure label="Conflictos" value={int(n.health.conflicts_total)} tone={n.health.conflicts_total ? 'bad' : undefined} />
            <Figure label="Rechazos 24 h" value={int(n.health.rejected_24h)} tone={n.health.rejected_24h ? 'warn' : undefined} />
          </dl>

          <nav className="tabs" aria-label="Vistas del nodo">
            {tabs.map((t) => (
              <Link key={t.v} to={`?vista=${t.v}`} aria-current={tab === t.v ? 'page' : undefined} replace>{t.label}</Link>
            ))}
          </nav>
          <div style={{ marginTop: 20 }}>
            {!n.state && tab !== 'exportar' ? (
              <Notice>
                Este nodo aún no ha enviado observaciones. Cuando publique en <span className="m">{n.topic}</span>, sus datos aparecerán aquí; si publica y no aparece, mira los rechazos en <Link className="link" to={`/evidencia?nodo=${n.node_id}&estado=REJECTED`}>evidencia cruda</Link>.
              </Notice>
            ) : tab === 'serie' ? (
              <SeriesTab node={n} />
            ) : tab === 'integridad' ? (
              <IntegrityTab node={n} />
            ) : tab === 'recepciones' ? (
              <ReceptionsTab nodeId={n.node_id} />
            ) : (
              <ExportTab node={n} />
            )}
          </div>
        </>
      )}
    </div>
  )
}

function RetireControl({ nodeId, retired }: { nodeId: string; retired: boolean }) {
  const canWrite = useCanWrite()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const m = useMutation({
    mutationFn: () => api.retireNode(nodeId, reason),
    onSuccess: () => {
      setOpen(false)
      void qc.invalidateQueries({ queryKey: ['node', nodeId] })
      void qc.invalidateQueries({ queryKey: ['nodes'] })
    },
  })
  if (!canWrite || retired) return null
  if (!open) return <button className="btn btn--quiet" onClick={() => setOpen(true)}>Dar de baja</button>
  return (
    <form className="panel panel-body" style={{ width: 'min(100%, 380px)' }} onSubmit={(e) => { e.preventDefault(); if (reason.trim().length >= 3) m.mutate() }}>
      <div className="field">
        <label htmlFor="reason">Motivo de la baja</label>
        <input id="reason" className="input" value={reason} onChange={(e) => setReason(e.target.value)} autoFocus placeholder="Reemplazado, averiado, fin de campaña…" />
        <span className="hint">Queda en la auditoría. El identificador no se podrá reutilizar.</span>
      </div>
      {m.isError && <p className="err small bad" style={{ marginTop: 8 }}>{(m.error as Error).message}</p>}
      <div className="flex gap-2" style={{ marginTop: 12 }}>
        <button className="btn btn--danger" type="submit" disabled={reason.trim().length < 3 || m.isPending}>{m.isPending ? 'Dando de baja…' : `Dar de baja ${nodeId}`}</button>
        <button className="btn btn--quiet" type="button" onClick={() => setOpen(false)}>Cancelar</button>
      </div>
    </form>
  )
}
