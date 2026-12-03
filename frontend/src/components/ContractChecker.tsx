// Validador en vivo: pega un mensaje y mira si el worker lo aceptaría y por qué no; al lado,
// lo que de verdad está llegando del nodo por MQTT (raw_messages, se refresca solo).
import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/endpoints'
import { onboardingApi, type CheckFinding, type ContractCheckResult } from '../api/onboarding'
import { ClassChip, When } from './Bits'
import { ErrorState, Notice } from './States'

const LEVEL: Record<CheckFinding['level'], [string, string]> = {
  error: ['chip--bad', 'Error'],
  warning: ['chip--warn', 'Aviso'],
  info: ['chip--cool', 'Nota'],
  ok: ['chip--ok', 'Bien'],
}

function Result({ r }: { r: ContractCheckResult }) {
  return (
    <div className="stack-sm" aria-live="polite">
      <div className="flex items-center gap-2 flex-wrap">
        {r.accepted ? <span className="chip chip--ok">Lo aceptaría el worker</span> : <span className="chip chip--bad">Rechazado · {r.rejection_code}</span>}
        {r.predicted_classification && <ClassChip c={r.predicted_classification} />}
        {r.time_quality && <span className="chip chip--muted">{r.time_quality}</span>}
      </div>
      {r.identity && (
        <p className="small">Identidad <span className="m">({String(r.identity.node_id)}, {String(r.identity.boot_counter)}, {String(r.identity.sample_sequence)})</span></p>
      )}
      <ul className="findings">
        {r.findings.map((f, i) => (
          <li key={i}>
            <span className={`chip ${LEVEL[f.level][0]}`}>{LEVEL[f.level][1]}</span>
            <div>
              <p>{f.message}{f.path && <> <span className="m muted">{f.path}</span></>}</p>
              {f.hint && <p className="muted small">{f.hint}</p>}
            </div>
          </li>
        ))}
      </ul>
      {r.observation_sha256 && <p className="muted xs">Huella JCS <span className="m">{r.observation_sha256.slice(0, 16)}…</span></p>}
    </div>
  )
}

export function ContractChecker({ nodeId, initial }: { nodeId: string; initial?: string }) {
  const [text, setText] = useState(initial ?? '')
  const m = useMutation({ mutationFn: () => onboardingApi.check(nodeId, text) })
  const live = useQuery({
    queryKey: ['raw-live', nodeId],
    queryFn: () => api.rawMessages({ node_id: nodeId, limit: 6 }),
    refetchInterval: 3000,
  })
  const items = live.data?.items ?? []
  return (
    <div className="split">
      <section className="panel" aria-labelledby="chk-h">
        <div className="panel-head"><h2 id="chk-h">Probar un mensaje</h2></div>
        <div className="panel-body stack-sm">
          <label htmlFor="chk-payload" className="small muted">Pega el JSON que envía tu nodo. No se guarda nada: es la misma validación que hace el worker.</label>
          <textarea id="chk-payload" className="textarea" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
          <div className="flex gap-2 flex-wrap">
            <button type="button" className="btn btn--primary" disabled={!text.trim() || m.isPending} onClick={() => m.mutate()}>{m.isPending ? 'Validando…' : 'Validar'}</button>
            {initial && <button type="button" className="btn btn--quiet" onClick={() => setText(initial)}>Restaurar el ejemplo</button>}
          </div>
          {m.isError && <ErrorState error={m.error} />}
          {m.data && <Result r={m.data} />}
        </div>
      </section>
      <aside className="panel" aria-labelledby="live-h">
        <div className="panel-head">
          <h2 id="live-h">Lo que está llegando</h2>
          <span className="chip chip--cool"><span className="pulse" aria-hidden="true" />cada 3 s</span>
        </div>
        {live.isError ? (
          <div className="panel-body"><ErrorState error={live.error} /></div>
        ) : items.length === 0 ? (
          <div className="panel-body">
            <Notice>Aún no llega nada de <span className="m">{nodeId}</span>. Enciende el nodo con el código de arriba; su primer mensaje aparecerá aquí, aceptado o con el motivo del rechazo.</Notice>
          </div>
        ) : (
          <ul className="live-list">
            {items.map((r) => (
              <li key={r.raw_message_id}>
                <Link to={`/evidencia/${r.raw_message_id}`} className="row-link">
                  <span className="flex items-center gap-2 flex-wrap">
                    {r.validation_status === 'REJECTED' ? <span className="chip chip--bad">{r.rejection_code ?? 'Rechazado'}</span> : <ClassChip c={r.classification} />}
                    {r.boot_counter !== null && <span className="m small">({r.boot_counter}, {r.sample_sequence ?? '—'})</span>}
                  </span>
                  <span className="muted xs"><When iso={r.server_received_at} rel /> · {r.topic.endsWith('/status') ? 'estado' : 'telemetría'} · {r.payload_size} B</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </aside>
    </div>
  )
}
