import { Link, useNavigate } from 'react-router-dom'
import type { AuditEvent, ObservationDetail, ObservationReception, RawMessage } from '../api/types'
import { eventLabel } from '../lib/labels'
import { bytes, duration, shortHash, utc } from '../lib/format'
import { ClassChip, CopyButton, Identity, SeverityChip, TimeQualityChip } from './Bits'

/** Tabla de recepciones crudas. Cada fila abre sus bytes. */
export function ReceptionsTable({ items, showNode = true, compact = false }: { items: RawMessage[]; showNode?: boolean; compact?: boolean }) {
  const nav = useNavigate()
  return (
    <>
      <div className={`tbl-wrap only-wide`} hidden={compact}>
        <table className="tbl">
          <thead>
            <tr>
              <th>Recepción</th>
              <th>Recibido en el servidor (UTC)</th>
              {showNode && <th>Nodo</th>}
              <th>Identidad</th>
              <th>Resultado</th>
              <th>MQTT</th>
              <th className="num">Tamaño</th>
              <th>SHA-256</th>
            </tr>
          </thead>
          <tbody>
            {items.map((r) => (
              <tr key={r.raw_message_id} data-href onClick={(e) => { if (!(e.target as HTMLElement).closest('a')) nav(`/evidencia/${r.raw_message_id}`) }}>
                <td><Link className="row-link m" to={`/evidencia/${r.raw_message_id}`}>#{r.raw_message_id}</Link></td>
                <td className="m cool">{utc(r.server_received_at)}</td>
                {showNode && <td className="m">{r.node_id ?? '—'}</td>}
                <td>{r.boot_counter !== null && r.boot_counter !== undefined ? <Identity boot={r.boot_counter} seq={r.sample_sequence} showNode={false} /> : <span className="muted">no legible</span>}</td>
                <td>
                  {r.validation_status === 'REJECTED' ? (
                    <span className="chip chip--bad" title="Guardado como rechazado, con su código">{r.rejection_code}</span>
                  ) : (
                    <ClassChip c={r.classification} />
                  )}
                </td>
                <td className="m muted">QoS {r.mqtt_qos}{r.mqtt_dup ? ', dup' : ''}{r.mqtt_retain ? ', retain' : ''}</td>
                <td className="num m">{bytes(r.payload_size)}</td>
                <td className="m muted" title={r.payload_sha256}>{shortHash(r.payload_sha256)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className={compact ? 'rows' : 'rows only-narrow'}>
        {items.map((r) => (
          <li key={r.raw_message_id}>
            <Link to={`/evidencia/${r.raw_message_id}`}>
              <div className="line">
                <span className="m">#{r.raw_message_id}</span>
                {r.validation_status === 'REJECTED' ? <span className="chip chip--bad">{r.rejection_code}</span> : <ClassChip c={r.classification} />}
              </div>
              <div className="meta">
                <span className="m cool">{utc(r.server_received_at)}</span>
                {r.boot_counter !== null && r.boot_counter !== undefined && <Identity boot={r.boot_counter} seq={r.sample_sequence} showNode={false} />}
                {showNode && <span className="m">{r.node_id}</span>}
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </>
  )
}

// Texto de cada evento a partir de sus `details` reales (worker/persistence/repository.py y
// backend/app). Solo se usan las claves que vienen: si falta una, no se inventa ni se imprime
// "undefined"; un evento desconocido se muestra con sus detalles tal cual.
function detailText(e: AuditEvent): string {
  const d = (e.details ?? {}) as Record<string, unknown>
  const has = (k: string) => d[k] !== undefined && d[k] !== null
  const short = (k: string) => String(d[k]).slice(0, 12)
  switch (e.event_type) {
    case 'SEQUENCE_GAP_DETECTED':
      return has('from') && has('to')
        ? `Faltaban las secuencias ${d.from} a ${d.to} (${Number(d.to) - Number(d.from) + 1}) antes de esta recepción.`
        : 'Faltaban secuencias antes de esta recepción.'
    case 'OUT_OF_ORDER_RECEIVED':
      return 'Llegó una secuencia menor que la última del arranque: rellena un hueco (típico del respaldo del nodo).'
    case 'DUPLICATE_RECEIVED':
      return 'Identidad ya guardada con la misma huella: reenvío, no crea dato nuevo.'
    case 'IDENTITY_CONFLICT':
      return `Misma identidad con contenido distinto${has('canonical_sha256') ? `: canónica ${short('canonical_sha256')}…, recibida ${short('received_sha256')}…` : ''}. La observación canónica no cambia.`
    case 'BOOT_REGRESSION':
      return `Llegó el arranque ${d.boot_counter} cuando ya se conocía el ${d.max_known}.`
    case 'MESSAGE_REJECTED':
      return `${d.rejection_code ?? 'Rechazado'}. Se guardaron los bytes y se confirmó al broker.`
    case 'WORKER_DISCONNECTED':
      return `${e.actor_id} perdió la conexión con el broker.${has('reason') ? ` ${d.reason}` : ''}`
    case 'WORKER_CONNECTED':
      return `${e.actor_id} conectó con ${d.broker_id ?? 'el broker'}${d.session_present ? ', con la sesión persistente intacta' : ', sesión nueva'}.`
    case 'NODE_REGISTERED':
      return `Tipo ${d.device_type_id} v${d.device_type_version}, primer arranque esperado ${d.initial_boot_counter}.`
    case 'NODE_RETIRED':
      return `Motivo: ${d.reason}`
    case 'MQTT_CREDENTIAL_ISSUED':
      return `Credencial #${d.credential_id}${has('rotated_credential_id') ? `, sustituye a #${d.rotated_credential_id}` : ''}.`
    case 'MQTT_CREDENTIAL_REVOKED':
      return has('credential_id') ? `Credencial #${d.credential_id} revocada.` : 'Credencial revocada.'
    case 'DEVICE_TYPE_VERSION_PUBLISHED':
      return `${d.device_type_id} v${d.version}, SHA-256 ${short('schema_sha256')}…`
    case 'LOGIN_SUCCEEDED':
    case 'LOGIN_FAILED':
    case 'LOGIN_THROTTLED':
    case 'LOGOUT':
      return [has('client_ip') && `Desde ${d.client_ip}`, has('reason') && String(d.reason)].filter(Boolean).join('. ')
    case 'PLATFORM_ADMIN_BOOTSTRAPPED':
      return `${d.email ?? ''}`
    case 'TENANT_CREATED':
      return `${d.name ?? ''}`
    default: {
      const keys = Object.keys(d)
      return keys.length ? JSON.stringify(d) : ''
    }
  }
}

function actorText(e: AuditEvent): string {
  if (e.actor_type === 'user') return `usuario #${e.actor_id}`
  if (e.actor_type === 'worker') return e.actor_id
  return `${e.actor_type} ${e.actor_id}`.trim()
}

/** Traza de auditoría sobre una espina: cuándo (reloj del servidor), qué, quién. */
export function AuditTrail({ events, showNode = false }: { events: AuditEvent[]; showNode?: boolean }) {
  return (
    <ol className="trail">
      {events.map((e) => (
        <li key={e.audit_event_id} data-sev={e.severity}>
          <time dateTime={e.occurred_at}>{utc(e.occurred_at)}</time>
          <div className="what">
            <strong style={{ fontWeight: 500 }}>{eventLabel[e.event_type] ?? e.event_type}</strong>
            {e.severity !== 'INFO' && <SeverityChip s={e.severity} />}
            {showNode && e.node_id && <Link className="link m small" to={`/nodos/${e.node_id}?vista=integridad`}>{e.node_id}</Link>}
            <span className={`small ${e.actor_type === 'user' ? 'amber' : 'muted'}`}>{actorText(e)}</span>
          </div>
          <div className="details">
            {detailText(e)}{' '}
            {e.raw_message_id != null && <Link className="link" to={`/evidencia/${e.raw_message_id}`}>Ver recepción #{e.raw_message_id}</Link>}
          </div>
        </li>
      ))}
    </ol>
  )
}

/** Los tres relojes, separados y con nombre. Nunca se sustituye uno por otro. */
export function Clocks({ deviceUtc, source, uncertainty, received, persisted }: { deviceUtc: string | null | undefined; source?: string; uncertainty?: number | null; received: string; persisted: string }) {
  const lag = deviceUtc ? new Date(received).getTime() - new Date(deviceUtc).getTime() : null
  const commit = new Date(persisted).getTime() - new Date(received).getTime()
  return (
    <div className="clocks panel">
      <div>
        <div className="who">Dispositivo</div>
        <div className="when cool">{deviceUtc ? utc(deviceUtc) : 'sin hora'}</div>
        <div className="delta">{source ?? ''}{uncertainty !== null && uncertainty !== undefined ? `, ±${uncertainty} ms` : ''}</div>
      </div>
      <div>
        <div className="who">Recepción en el servidor</div>
        <div className="when cool">{utc(received)}</div>
        <div className="delta">{lag === null ? 'sin reloj del dispositivo para comparar' : `${lag >= 0 ? '+' : '−'}${duration(Math.abs(lag))} respecto al dispositivo`}</div>
      </div>
      <div>
        <div className="who">Persistencia (COMMIT)</div>
        <div className="when cool">{utc(persisted)}</div>
        <div className="delta">+{duration(commit)} tras la recepción</div>
      </div>
    </div>
  )
}

export function ObservationSummary({ o }: { o: ObservationDetail }) {
  return (
    <div className="stack" style={{ ['--gap' as string]: '16px' }}>
      <div>
        <div className="reading" style={{ fontSize: '1.5rem' }}><Identity node={o.node_id} boot={o.boot_counter} seq={o.sample_sequence} /></div>
        <div className="flex flex-wrap gap-2" style={{ marginTop: 10 }}>
          <ClassChip c={o.classification} />
          <TimeQualityChip q={o.time_quality} />
          <span className="chip chip--muted">{o.delivery_type === 'BACKLOG' ? 'Desde el respaldo del nodo' : 'En vivo'}</span>
          {o.receptions > 1 && <span className="chip">{o.receptions} recepciones</span>}
        </div>
      </div>
      <Clocks deviceUtc={o.device_utc} source={o.time_source} uncertainty={o.time_uncertainty_ms} received={o.server_received_at} persisted={o.persisted_at} />
      <div className="panel">
        <div className="panel-head">
          <h3>data</h3>
          <span className="muted xs">vista formateada; la evidencia son los bytes de la recepción</span>
        </div>
        <pre className="code">{JSON.stringify(o.data, null, 2)}</pre>
      </div>
      <dl className="kv">
        <dt>Observación</dt>
        <dd className="m">#{o.observation_id}</dd>
        <dt>Huella de observación</dt>
        <dd className="flex items-center gap-2 flex-wrap"><span className="m muted" title={o.observation_sha256}>{shortHash(o.observation_sha256, 24)}</span><CopyButton text={o.observation_sha256} /></dd>
        <dt>Tipo y esquema</dt>
        <dd className="m">{o.device_type_id} v{o.device_type_version}, sobre {o.schema_version}</dd>
      </dl>
      <div>
        <h3 style={{ marginBottom: 8 }}>Recepciones de esta identidad</h3>
        <ObservationReceptions items={o.reception_list} />
        {o.reception_list_truncated && <p className="muted small" style={{ marginTop: 8 }}>Hay más recepciones de esta identidad que las listadas; búscalas en Evidencia.</p>}
      </div>
    </div>
  )
}

/** Recepciones de una identidad (resumen; los bytes se abren en su página). */
function ObservationReceptions({ items }: { items: ObservationReception[] }) {
  return (
    <ul className="rows">
      {items.map((r) => (
        <li key={r.raw_message_id}>
          <Link to={`/evidencia/${r.raw_message_id}`}>
            <div className="line">
              <span className="m">#{r.raw_message_id}</span>
              <ClassChip c={r.classification} />
            </div>
            <div className="meta">
              <span className="m cool">{utc(r.server_received_at)}</span>
              <span className="m muted">{r.receiver_id}{r.mqtt_dup ? ', dup' : ''}{r.mqtt_retain ? ', retain' : ''}</span>
              <span className="m muted" title={r.payload_sha256}>{bytes(r.payload_size)}, {shortHash(r.payload_sha256)}</span>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  )
}
