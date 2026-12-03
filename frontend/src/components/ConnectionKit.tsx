// Kit de conexión: credenciales, topic, JSON de ejemplo y código listo para cada plataforma.
// La contraseña solo existe en el navegador justo después del alta (o de una rotación).
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { onboardingApi } from '../api/onboarding'
import { CopyButton } from './Bits'
import { ErrorState, Notice, SkeletonBlock } from './States'

export function ConnectionKit({ nodeId, password, platform }: { nodeId: string; password?: string; platform?: string }) {
  const kit = useQuery({ queryKey: ['kit', nodeId], queryFn: () => onboardingApi.kit(nodeId) })
  const preferred = useMemo(() => {
    const list = kit.data?.snippets ?? []
    return (list.find((s) => platform && s.platforms.includes(platform)) ?? list[0])?.id
  }, [kit.data, platform])
  const [tab, setTab] = useState<string | undefined>(undefined)
  if (kit.isLoading) return <SkeletonBlock height={320} />
  if (kit.isError) return <ErrorState error={kit.error} retry={() => void kit.refetch()} />
  const k = kit.data!
  const fill = (code: string) => (password ? code.split(k.password_placeholder).join(password) : code)
  const current = k.snippets.find((s) => s.id === (tab ?? preferred)) ?? k.snippets[0]!
  const example = JSON.stringify(k.example_payload, null, 2)
  const rows: [string, string, boolean?][] = [
    ['Broker', `${k.broker.host}:${k.broker.port}${k.broker.tls ? ' · TLS' : ' · sin TLS'}`],
    ['Client ID', k.client_id],
    ['Usuario', k.username],
    ...(password ? ([['Contraseña', password, true]] as [string, string, boolean][]) : []),
    ['Topic de telemetría', k.topic],
    ['Topic de estado', k.status_topic],
    ['Primer boot_counter', String(k.initial_boot_counter)],
    ['Tipo de dispositivo', `${k.device_type_id} v${k.device_type_version}`],
  ]
  return (
    <div className="stack">
      <section className="panel" aria-labelledby="kit-cred">
        <div className="panel-head">
          <h2 id="kit-cred">Conexión MQTT</h2>
          <CopyButton text={rows.map(([a, b]) => `${a}: ${b}`).join('\n')} label="Copiar todo" />
        </div>
        <dl className="kv panel-body">
          {rows.map(([a, b, secret]) => (
            <div key={a} style={{ display: 'contents' }}>
              <dt>{a}</dt>
              <dd className="flex items-center gap-2 flex-wrap">
                <span className={`m${secret ? ' amber' : ''}`} style={{ wordBreak: 'break-all' }}>{b}</span>
                <CopyButton text={b} />
              </dd>
            </div>
          ))}
        </dl>
        <div className="panel-body rule-top">
          {password ? (
            <Notice tone="warn">La contraseña se muestra <strong>solo ahora</strong>: la plataforma guarda únicamente su hash. Ya va puesta en el código de abajo. Si se pierde, rota la credencial.</Notice>
          ) : (
            <p className="muted small">La contraseña se mostró una sola vez al registrar el nodo. En el código aparece como <span className="m">{k.password_placeholder}</span>; si se perdió, rota la credencial del nodo.</p>
          )}
        </div>
      </section>

      <section className="panel" aria-labelledby="kit-code">
        <div className="panel-head wrap">
          <h2 id="kit-code">Código para tu placa</h2>
          <div className="seg" role="tablist" aria-label="Plataforma">
            {k.snippets.map((s) => (
              <button key={s.id} type="button" role="tab" aria-selected={s.id === current.id} aria-pressed={s.id === current.id} onClick={() => setTab(s.id)}>{s.title}</button>
            ))}
          </div>
        </div>
        <div className="panel-body">
          <ol className="steps">
            {current.notes.map((n) => <li key={n}>{n}</li>)}
          </ol>
        </div>
        <div className="code-head">
          <span className="m small">{current.filename}</span>
          <CopyButton text={fill(current.code)} label="Copiar código" />
        </div>
        <pre className="code nowrap" tabIndex={0}><code>{fill(current.code)}</code></pre>
      </section>

      <section className="panel" aria-labelledby="kit-json">
        <div className="panel-head">
          <h2 id="kit-json">Mensaje de ejemplo (contrato v1)</h2>
          <CopyButton text={example} label="Copiar JSON" />
        </div>
        <pre className="code nowrap" tabIndex={0}><code>{example}</code></pre>
        <div className="panel-body rule-top">
          <h3 className="h-small">Reglas que no se negocian</h3>
          <ul className="rules">
            {k.rules.map((r) => <li key={r}>{r}</li>)}
          </ul>
        </div>
      </section>
    </div>
  )
}
