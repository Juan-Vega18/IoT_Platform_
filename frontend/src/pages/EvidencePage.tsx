import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api/endpoints'
import type { Classification } from '../api/types'
import { useAuth } from '../auth/AuthProvider'
import { ReceptionsTable } from '../components/Evidence'
import { Empty, ErrorState, SkeletonRows } from '../components/States'
import { classificationLabel, known } from '../lib/labels'

/** Paginación por cursor: guarda la pila de cursores para poder volver atrás. */
export function usePager() {
  const [sp] = useSearchParams()
  const key = `${sp.get('estado')}|${sp.get('clase')}|${sp.get('nodo')}`
  const [stack, setStack] = useState<(string | undefined)[]>([undefined])
  useEffect(() => setStack([undefined]), [key])
  const cursor = stack[stack.length - 1]
  return {
    cursor,
    controls: (next: string | null | undefined) => (
      <div className="flex items-center gap-3">
        <button className="btn btn--sm" disabled={stack.length < 2} onClick={() => setStack((s) => s.slice(0, -1))}>Más recientes</button>
        <button className="btn btn--sm" disabled={!next} onClick={() => setStack((s) => [...s, next ?? undefined])}>Más antiguas</button>
        <span className="muted small">Página {stack.length}</span>
      </div>
    ),
  }
}

const classes: Classification[] = ['NEW', 'GAP', 'OUT_OF_ORDER', 'DUPLICATED', 'IDENTITY_CONFLICT']

export function ReceptionFilters({ withNode = false, nodes = [] as string[] }: { withNode?: boolean; nodes?: string[] }) {
  const [sp, setSp] = useSearchParams()
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(sp)
    if (v) next.set(k, v)
    else next.delete(k)
    if (k === 'estado' && v === 'REJECTED') next.delete('clase')
    setSp(next, { replace: true })
  }
  return (
    <div className="toolbar">
      {withNode && (
        <div className="field">
          <label htmlFor="f-node">Nodo</label>
          <select id="f-node" className="select" value={sp.get('nodo') ?? ''} onChange={(e) => set('nodo', e.target.value)}>
            <option value="">Todos</option>
            {nodes.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </div>
      )}
      <div className="field">
        <label htmlFor="f-status">Validación</label>
        <select id="f-status" className="select" value={sp.get('estado') ?? ''} onChange={(e) => set('estado', e.target.value)}>
          <option value="">Todas</option>
          <option value="ACCEPTED">Aceptadas</option>
          <option value="REJECTED">Rechazadas</option>
        </select>
      </div>
      <div className="field">
        <label htmlFor="f-class">Clasificación</label>
        <select id="f-class" className="select" value={sp.get('clase') ?? ''} onChange={(e) => set('clase', e.target.value)} disabled={sp.get('estado') === 'REJECTED'}>
          <option value="">Todas</option>
          {classes.map((c) => <option key={c} value={c}>{classificationLabel[c]}</option>)}
        </select>
      </div>
    </div>
  )
}

export function EvidencePage() {
  const { tenant } = useAuth()
  const [sp] = useSearchParams()
  const node = sp.get('nodo') ?? ''
  const status = sp.get('estado') ?? ''
  const cls = sp.get('clase') ?? ''
  const pager = usePager()
  const nodes = useQuery({ queryKey: ['nodes', tenant?.tenant_id], queryFn: () => api.nodes(tenant!.tenant_id, 'all'), enabled: !!tenant })
  const q = useQuery({
    queryKey: ['raw', node, status, cls, pager.cursor, tenant?.tenant_id],
    queryFn: () => api.rawMessages({ node_id: node || undefined, validation_status: status === 'ACCEPTED' || status === 'REJECTED' ? status : undefined, classification: known(classificationLabel, cls) ? cls : undefined, limit: 50, cursor: pager.cursor }),
    placeholderData: (prev) => prev,
  })
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Evidencia cruda</h1>
          <p>Cada mensaje que entregó el broker, guardado con sus bytes exactos antes de interpretarlo. Los rechazados también: se guardan con su código, nunca se descartan.</p>
        </div>
      </div>
      <div className="stack">
        <ReceptionFilters withNode nodes={(nodes.data ?? []).map((n) => n.node_id)} />
        {q.isLoading ? (
          <SkeletonRows rows={10} cols={8} />
        ) : q.isError ? (
          <ErrorState error={q.error} retry={() => void q.refetch()} />
        ) : !q.data?.items.length ? (
          <Empty title="Ninguna recepción con este filtro">Quita algún filtro para ver más.</Empty>
        ) : (
          <>
            <ReceptionsTable items={q.data.items} />
            {pager.controls(q.data.next_cursor)}
          </>
        )}
      </div>
    </div>
  )
}
