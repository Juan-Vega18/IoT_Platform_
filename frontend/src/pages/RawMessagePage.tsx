import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../api/endpoints'
import type { RawMessageDetail } from '../api/types'
import { ClassChip, CopyButton, Identity } from '../components/Bits'
import { Clocks } from '../components/Evidence'
import { Icon } from '../components/Icon'
import { ErrorState, Notice, SkeletonBlock } from '../components/States'
import { base64ToBytes, hexDump, sha256Hex, strictUtf8 } from '../lib/bytes'
import { bytes as fmtBytes, utc } from '../lib/format'
import { classificationHelp, known, rejectionHelp } from '../lib/labels'

type View = 'text' | 'hex' | 'pretty'

function useVerified(d: RawMessageDetail | undefined) {
  const [state, setState] = useState<{ sha: string; size: number } | null>(null)
  useEffect(() => {
    setState(null)
    if (!d) return
    const b = base64ToBytes(d.payload_base64)
    void sha256Hex(b).then((sha) => setState({ sha, size: b.length }))
  }, [d])
  return state
}

export function RawMessagePage() {
  const { rawId = '' } = useParams()
  const q = useQuery({ queryKey: ['raw-one', rawId], queryFn: () => api.rawMessage(Number(rawId)) })
  const d = q.data
  const payload = useMemo(() => (d ? base64ToBytes(d.payload_base64) : null), [d])
  const text = useMemo(() => (payload ? strictUtf8(payload) : null), [payload])
  const parsed = useMemo(() => {
    if (text === null) return undefined
    try {
      return JSON.parse(text) as unknown
    } catch {
      return undefined
    }
  }, [text])
  const [view, setView] = useState<View>('text')
  useEffect(() => {
    if (payload && text === null) setView('hex')
  }, [payload, text])
  const verified = useVerified(d)
  const canonical = useQuery({
    queryKey: ['raw-one', String(d?.canonical_raw_message_id)],
    queryFn: () => api.rawMessage(d!.canonical_raw_message_id!),
    enabled: !!d?.canonical_raw_message_id && d.classification === 'IDENTITY_CONFLICT',
  })

  if (q.isLoading) return <div className="page"><SkeletonBlock height={420} /></div>
  if (q.isError || !d || !payload) return <div className="page"><ErrorState error={q.error} retry={() => void q.refetch()} /></div>

  const detail = d.rejection_detail as Record<string, unknown> | null
  const badOffset = typeof detail?.byte_offset === 'number' ? detail.byte_offset : null
  const match = verified ? verified.sha === d.payload_sha256 && verified.size === d.payload_size : null
  const download = () => {
    const url = URL.createObjectURL(new Blob([payload as BlobPart], { type: 'application/octet-stream' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `recepcion-${d.raw_message_id}.bin`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="page">
      <p><Link className="link small" to="/evidencia">Evidencia cruda</Link></p>
      <div className="page-head" style={{ marginTop: 8 }}>
        <div style={{ minWidth: 0 }}>
          <h1>Recepción <span className="mono-id">#{d.raw_message_id}</span></h1>
          <p>
            Recibida por <span className="m ink-2">{d.receiver_id}</span> desde <span className="m ink-2">{d.broker_id}</span> en el topic <span className="m ink-2">{d.topic}</span>.
          </p>
        </div>
        <button className="btn" onClick={download}><Icon name="download" />Descargar bytes</button>
      </div>

      <div className="split">
        <div className="stack">
          {match === null ? (
            <Notice>Calculando el SHA-256 de los bytes en este navegador…</Notice>
          ) : match ? (
            <Notice tone="ok">
              Huella verificada en este navegador: los {fmtBytes(d.payload_size)} recibidos producen el SHA-256 guardado.
            </Notice>
          ) : (
            <Notice tone="bad">
              La huella no coincide. Guardado <span className="m">{d.payload_sha256}</span>, calculado <span className="m">{verified?.sha}</span>. No uses este contenido hasta revisarlo.
            </Notice>
          )}
          {d.integrity.sha256_matches && d.integrity.size_matches ? (
            <Notice tone="ok">
              PostgreSQL también recalculó la huella sobre los bytes guardados ({fmtBytes(d.integrity.computed_size)}): coincide con la registrada al recibir.
            </Notice>
          ) : (
            <Notice tone="bad">
              PostgreSQL recalculó la huella de los bytes guardados y no coincide con la registrada: guardada <span className="m">{d.integrity.stored_sha256}</span> ({d.integrity.stored_size} B), recalculada <span className="m">{d.integrity.computed_sha256}</span> ({d.integrity.computed_size} B).
            </Notice>
          )}
          {d.validation_status === 'REJECTED' && d.rejection_code && (
            <Notice tone="bad">
              <strong style={{ fontWeight: 500 }}>Rechazado: {d.rejection_code}.</strong> {known(rejectionHelp, d.rejection_code) ? rejectionHelp[d.rejection_code] : null} Se guardó igual, con este código, y se confirmó al broker.
              {detail && <pre className="m small" style={{ margin: '8px 0 0', whiteSpace: 'pre-wrap' }}>{JSON.stringify(detail, null, 2)}</pre>}
            </Notice>
          )}

          <div className="panel">
            <div className="panel-head">
              <h2>Payload</h2>
              <div className="seg" role="group" aria-label="Cómo mostrar el payload">
                <button type="button" aria-pressed={view === 'text'} onClick={() => setView('text')} disabled={text === null}>Texto exacto</button>
                <button type="button" aria-pressed={view === 'hex'} onClick={() => setView('hex')}>Hexadecimal</button>
                <button type="button" aria-pressed={view === 'pretty'} onClick={() => setView('pretty')} disabled={parsed === undefined}>JSON formateado</button>
              </div>
            </div>
            {view === 'text' && text !== null && (
              <>
                <pre className="code">{text}</pre>
                <div className="panel-body flex items-center justify-between gap-3 flex-wrap" style={{ borderTop: '1px solid var(--color-rule)' }}>
                  <span className="muted small">Decodificado como UTF-8 estricto, sin reformatear: es lo que envió el nodo.</span>
                  <CopyButton text={text} label="Copiar texto" />
                </div>
              </>
            )}
            {view === 'hex' && (
              <>
                <pre className="code nowrap"><HexView bytes={payload} mark={badOffset} /></pre>
                {text === null && <div className="panel-body muted small" style={{ borderTop: '1px solid var(--color-rule)' }}>Los bytes no son UTF-8 válido, así que solo se muestran en hexadecimal.{badOffset !== null && ` El primer byte inválido está en el desplazamiento ${badOffset}.`}</div>}
              </>
            )}
            {view === 'pretty' && parsed !== undefined && (
              <>
                <pre className="code">{JSON.stringify(parsed, null, 2)}</pre>
                <div className="panel-body muted small" style={{ borderTop: '1px solid var(--color-rule)' }}>Vista para leer. Reordenar o sangrar cambia los bytes, así que esta vista no es la evidencia.</div>
              </>
            )}
          </div>

          {d.classification === 'IDENTITY_CONFLICT' && (
            <div className="panel">
              <div className="panel-head">
                <h2>Diferencias con la recepción canónica</h2>
                {d.canonical_raw_message_id && <Link className="link small m" to={`/evidencia/${d.canonical_raw_message_id}`}>#{d.canonical_raw_message_id}</Link>}
              </div>
              {canonical.isLoading ? <div className="panel-body"><SkeletonBlock height={120} /></div> : canonical.data ? <ConflictDiff a={canonical.data} b={d} /> : <div className="panel-body"><ErrorState error={canonical.error} /></div>}
            </div>
          )}
        </div>

        <aside className="stack">
          <div className="panel">
            <div className="panel-head"><h2>Identidad</h2>{d.validation_status === 'ACCEPTED' ? <ClassChip c={d.classification} /> : <span className="chip chip--bad">Rechazado</span>}</div>
            <div className="panel-body">
              {d.boot_counter !== null && d.boot_counter !== undefined ? (
                <div className="reading" style={{ fontSize: '1.375rem' }}><Identity node={d.node_id} boot={d.boot_counter} seq={d.sample_sequence} /></div>
              ) : (
                <p className="muted">No se pudo leer la identidad del mensaje. El nodo del topic es <span className="m ink-2">{d.node_id ?? '—'}</span>.</p>
              )}
              {known(classificationHelp, d.classification) && <p className="muted small" style={{ marginTop: 10 }}>{classificationHelp[d.classification]}</p>}
              <div className="flex flex-wrap gap-3" style={{ marginTop: 12 }}>
                {d.observation_id && d.node_id && <Link className="link small" to={`/nodos/${d.node_id}?vista=serie&obs=${d.observation_id}`}>Abrir la observación</Link>}
                {d.canonical_raw_message_id && d.classification !== 'IDENTITY_CONFLICT' && <Link className="link small" to={`/evidencia/${d.canonical_raw_message_id}`}>Ver la recepción canónica</Link>}
              </div>
            </div>
          </div>
          <Clocks deviceUtc={parsedDeviceUtc(parsed)} source={parsedSource(parsed)} received={d.server_received_at} persisted={d.persisted_at} />
          <div className="panel">
            <div className="panel-head"><h2>Recepción MQTT</h2></div>
            <dl className="kv panel-body">
              <dt>QoS</dt><dd className="m">{d.mqtt_qos}</dd>
              <dt>Retain</dt><dd className="m">{String(d.mqtt_retain)}</dd>
              <dt>Dup</dt><dd className="m">{String(d.mqtt_dup)}</dd>
              <dt>Tamaño</dt><dd className="m">{d.payload_size} bytes</dd>
              <dt>SHA-256</dt><dd><span className="m muted" style={{ wordBreak: 'break-all' }}>{d.payload_sha256}</span></dd>
              {d.observation_sha256 && (<><dt>Huella de observación</dt><dd><span className="m muted" style={{ wordBreak: 'break-all' }}>{d.observation_sha256}</span></dd></>)}
              <dt>Recibido</dt><dd className="m cool">{utc(d.server_received_at)}</dd>
            </dl>
          </div>
        </aside>
      </div>
    </div>
  )
}

function parsedDeviceUtc(p: unknown): string | null {
  const t = (p as { time?: { device_utc?: string | null } } | undefined)?.time
  return t?.device_utc ?? null
}
function parsedSource(p: unknown): string | undefined {
  const t = (p as { time?: { source?: string } } | undefined)?.time
  return t?.source ? `según el payload: ${t.source}` : undefined
}

function HexView({ bytes, mark }: { bytes: Uint8Array; mark: number | null }) {
  const rows = hexDump(bytes)
  return (
    <span className="hex">
      {rows.map((r, i) => {
        const start = i * 16
        const hit = mark !== null && mark >= start && mark < start + 16
        return (
          <span key={r.offset} style={{ display: 'contents' }}>
            <span className="off">{r.offset}</span>
            <span>
              {hit
                ? r.hex.split(' ').map((h, j) => (start + j === mark ? <mark key={j}>{h}</mark> : <span key={j}>{h}</span>)).reduce<ReactNode[]>((acc, el, j) => (j ? [...acc, ' ', el] : [el]), [])
                : r.hex}
            </span>
            <span className="asc">{r.ascii}</span>
          </span>
        )
      })}
    </span>
  )
}

function ConflictDiff({ a, b }: { a: RawMessageDetail; b: RawMessageDetail }) {
  const fmt = (d: RawMessageDetail) => {
    const t = strictUtf8(base64ToBytes(d.payload_base64))
    try {
      return JSON.stringify(JSON.parse(t ?? ''), null, 2).split('\n')
    } catch {
      return (t ?? '').split('\n')
    }
  }
  const la = fmt(a)
  const lb = fmt(b)
  const n = Math.max(la.length, lb.length)
  const lines: { kind: 'same' | 'minus' | 'plus'; text: string }[] = []
  for (let i = 0; i < n; i++) {
    if (la[i] === lb[i]) lines.push({ kind: 'same', text: `  ${la[i] ?? ''}` })
    else {
      if (la[i] !== undefined) lines.push({ kind: 'minus', text: `− ${la[i]}` })
      if (lb[i] !== undefined) lines.push({ kind: 'plus', text: `+ ${lb[i]}` })
    }
  }
  const changed = lines.filter((l) => l.kind === 'plus').length
  // Solo las líneas distintas con dos de contexto; lo igual se resume.
  const keep = lines.map((l, i) => lines.slice(Math.max(0, i - 2), i + 3).some((x) => x.kind !== 'same') || l.kind !== 'same')
  const shown: { kind: 'same' | 'minus' | 'plus' | 'fold'; text: string }[] = []
  for (let i = 0; i < lines.length; i++) {
    if (keep[i]) shown.push(lines[i]!)
    else {
      let j = i
      while (j < lines.length && !keep[j]) j++
      shown.push({ kind: 'fold', text: `  … ${j - i} líneas iguales` })
      i = j - 1
    }
  }
  return (
    <>
      <div className="panel-body small muted">Comparación línea a línea sobre la vista formateada. En rojo, la canónica #{a.raw_message_id}; en verde, esta recepción. {changed} línea{changed === 1 ? '' : 's'} distinta{changed === 1 ? '' : 's'}.</div>
      <pre className="code nowrap">
        {shown.map((l, i) => (
          <span key={i} className={`diff-line ${l.kind === 'same' ? '' : l.kind === 'fold' ? 'muted' : l.kind}`}>{l.text}</span>
        ))}
      </pre>
    </>
  )
}
