import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ApiError } from '../api/client'
import { api } from '../api/endpoints'
import type { NodeCreated } from '../api/types'
import { useAuth, useCanWrite } from '../auth/AuthProvider'
import { CopyButton } from '../components/Bits'
import { ErrorState, Notice } from '../components/States'

const SLUG = /^[a-z0-9][a-z0-9-]{2,63}$/

export function NodeNewPage() {
  const { tenant } = useAuth()
  const canWrite = useCanWrite()
  const qc = useQueryClient()
  const types = useQuery({ queryKey: ['device-types'], queryFn: api.deviceTypes })
  const [nodeId, setNodeId] = useState('')
  const [alias, setAlias] = useState('')
  const [type, setType] = useState('')
  const [boot, setBoot] = useState('0')
  const [touched, setTouched] = useState(false)
  const [created, setCreated] = useState<NodeCreated | null>(null)

  const m = useMutation({
    mutationFn: () => {
      const [id, v] = type.split('@')
      return api.createNode(tenant!.tenant_id, { node_id: nodeId, alias: alias || undefined, device_type_id: id!, device_type_version: Number(v), initial_boot_counter: Number(boot) })
    },
    onSuccess: (r) => {
      setCreated(r)
      void qc.invalidateQueries({ queryKey: ['nodes'] })
    },
  })
  const serverErr = m.error instanceof ApiError ? m.error.fieldErrors() : {}
  const idErr = touched && !SLUG.test(nodeId) ? 'De 3 a 64 caracteres: minúsculas, dígitos y guiones; empieza por letra o dígito.' : serverErr.node_id
  const bootErr = touched && !/^\d+$/.test(boot) ? 'Un entero mayor o igual que 0.' : serverErr.initial_boot_counter
  const typeErr = touched && !type ? 'Elige el tipo de dispositivo.' : serverErr.device_type_id
  const topic = `iot/v1/${tenant?.tenant_id ?? '{tenant}'}/${nodeId || '{node_id}'}/telemetry`

  function submit(e: FormEvent) {
    e.preventDefault()
    setTouched(true)
    if (!SLUG.test(nodeId) || !type || !/^\d+$/.test(boot)) return
    m.mutate()
  }

  if (!canWrite) {
    return (
      <div className="page">
        <h1>Registrar nodo</h1>
        <div style={{ marginTop: 16 }}><Notice tone="warn">Tu rol en {tenant?.name} es de lectura. Pide a un owner u operator que registre el nodo.</Notice></div>
      </div>
    )
  }

  if (created) {
    const c = created.mqtt as NodeCreated['mqtt'] & { host?: string; port?: number; tls?: boolean }
    const rows: [string, string][] = [
      ['Topic de publicación', c.topic],
      ['Client ID', c.client_id],
      ['Usuario', c.username],
      ['Contraseña', c.password],
      ...(c.host ? ([['Broker', `${c.host}:${c.port ?? 8883}${c.tls ? ' (TLS)' : ''}`]] as [string, string][]) : []),
    ]
    return (
      <div className="page">
        <div className="page-head">
          <div>
            <h1>Nodo <span className="m">{created.node.node_id}</span> registrado</h1>
            <p>Graba estas credenciales en el firmware ahora. La contraseña no se vuelve a mostrar; si se pierde, hay que rotarla.</p>
          </div>
        </div>
        <div className="panel" style={{ maxWidth: 760 }}>
          <div className="panel-head"><h2>Credenciales MQTT</h2><CopyButton text={rows.map(([k, v]) => `${k}: ${v}`).join('\n')} label="Copiar todo" /></div>
          <dl className="kv panel-body">
            {rows.map(([k, v]) => (
              <div key={k} style={{ display: 'contents' }}>
                <dt>{k}</dt>
                <dd className="flex items-center gap-2 flex-wrap"><span className="m">{v}</span><CopyButton text={v} /></dd>
              </div>
            ))}
          </dl>
        </div>
        <div style={{ marginTop: 16, maxWidth: 760 }}>
          <Notice>El primer mensaje debe traer <span className="m">node.boot_counter</span> mayor o igual que {created.node.initial_boot_counter} y empezar en <span className="m">sample_sequence</span> 0; si empieza más arriba, la plataforma lo registra como hueco.</Notice>
        </div>
        <div className="flex gap-3 flex-wrap" style={{ marginTop: 20 }}>
          <Link className="btn btn--primary" to={`/nodos/${created.node.node_id}`}>Abrir el nodo</Link>
          <button className="btn" onClick={() => { setCreated(null); setNodeId(''); setAlias(''); setTouched(false); m.reset() }}>Registrar otro</button>
        </div>
      </div>
    )
  }

  return (
    <div className="page">
      <p><Link className="link small" to="/nodos">Nodos</Link></p>
      <div className="page-head" style={{ marginTop: 8 }}>
        <div>
          <h1>Registrar nodo</h1>
          <p>El identificador es permanente: no se cambia ni se reutiliza, aunque el nodo se dé de baja.</p>
        </div>
      </div>
      <div className="split">
        <form className="panel panel-body" onSubmit={submit} noValidate>
          <div className="form-grid">
            <div className="field span-2">
              <label htmlFor="node_id">Identificador del nodo</label>
              <input id="node_id" className="input m" value={nodeId} onChange={(e) => setNodeId(e.target.value.toLowerCase())} placeholder="lab-a-env-004" aria-invalid={!!idErr} aria-describedby="node_id-h" autoComplete="off" spellCheck={false} />
              <span id="node_id-h" className={idErr ? 'err' : 'hint'}>{idErr ?? 'Es el node.id que enviará el firmware.'}</span>
            </div>
            <div className="field span-2">
              <label htmlFor="alias">Alias</label>
              <input id="alias" className="input" value={alias} onChange={(e) => setAlias(e.target.value)} placeholder="Dónde está o qué mide" maxLength={120} />
              <span className="hint">Opcional. Se puede cambiar después.</span>
            </div>
            <div className="field">
              <label htmlFor="type">Tipo de dispositivo</label>
              {types.isError ? (
                <ErrorState error={types.error} retry={() => void types.refetch()} />
              ) : (
                <select id="type" className="select" value={type} onChange={(e) => setType(e.target.value)} aria-invalid={!!typeErr} disabled={types.isLoading}>
                  <option value="">{types.isLoading ? 'Cargando…' : 'Elige uno'}</option>
                  {(types.data ?? []).map((t) => (
                    <option key={`${t.device_type_id}@${t.version}`} value={`${t.device_type_id}@${t.version}`}>{t.device_type_id} v{t.version}</option>
                  ))}
                </select>
              )}
              {typeErr ? <span className="err">{typeErr}</span> : <span className="hint">Define qué esquema se exige a <span className="m">data</span>.</span>}
            </div>
            <div className="field">
              <label htmlFor="boot">Primer arranque esperado</label>
              <input id="boot" className="input m" inputMode="numeric" value={boot} onChange={(e) => setBoot(e.target.value)} aria-invalid={!!bootErr} />
              <span className={bootErr ? 'err' : 'hint'}>{bootErr ?? 'Si el nodo ya tiene historia, su boot_counter actual.'}</span>
            </div>
          </div>
          {m.isError && !Object.keys(serverErr).length && <div style={{ marginTop: 16 }}><ErrorState error={m.error} /></div>}
          {m.isError && Object.keys(serverErr).length > 0 && (m.error as ApiError).problem.detail && (
            <div style={{ marginTop: 16 }}><Notice tone="bad">{(m.error as ApiError).problem.detail}</Notice></div>
          )}
          <div className="flex gap-3" style={{ marginTop: 20 }}>
            <button className="btn btn--primary" type="submit" disabled={m.isPending}>{m.isPending ? 'Registrando…' : 'Registrar nodo'}</button>
            <Link className="btn btn--quiet" to="/nodos">Cancelar</Link>
          </div>
        </form>
        <aside className="panel">
          <div className="panel-head"><h2>Lo que publicará</h2></div>
          <dl className="kv panel-body">
            <dt>Topic</dt>
            <dd className="m">{topic}</dd>
            <dt>QoS</dt>
            <dd>1, con sesión persistente</dd>
            <dt>Identidad</dt>
            <dd><span className="m">({nodeId || 'node_id'}, boot_counter, sample_sequence)</span></dd>
          </dl>
          <div className="panel-body" style={{ borderTop: '1px solid var(--color-rule)' }}>
            <p className="muted small">Las credenciales MQTT se generan al registrar y se muestran una sola vez.</p>
          </div>
        </aside>
      </div>
    </div>
  )
}
