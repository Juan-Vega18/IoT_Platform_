// Simulador: nodos sin hardware que publican por el broker real (servicio simulator/).
// Sirven para probar la plataforma, el worker y las gráficas; sus datos no son mediciones.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/endpoints'
import { onboardingApi, type DeviceTypeFields, type SimConfig, type SimField, type Simulation } from '../api/onboarding'
import { useAuth, useCanWrite } from '../auth/AuthProvider'
import { When } from '../components/Bits'
import { DeviceArt } from '../components/DeviceArt'
import { Empty, ErrorState, Notice, SkeletonRows } from '../components/States'
import '../styles/onboarding.css'

const SLUG = /^[a-z0-9][a-z0-9-]{2,63}$/

type FieldRow = { on: boolean; base: string; amplitude: string; period_s: string; noise_sd: string; null_pct: string }
type Form = {
  rate_hz: string; time_source: SimConfig['time_source']; clock_offset_s: string
  fields: Record<string, FieldRow>; constants: Record<string, string>
  gap_pct: string; dup_pct: string; reboot_min: string; outage_min: string; outage_s: string; seed: string
}

const n = (s: string) => Number(String(s).replace(',', '.'))
const blankRow = (lo?: number | null, hi?: number | null): FieldRow => {
  const mid = lo != null && hi != null ? (lo + hi) / 2 : lo != null ? lo + 20 : 21
  const amp = lo != null && hi != null ? (hi - lo) / 10 : 2
  return { on: false, base: String(+mid.toFixed(2)), amplitude: String(+amp.toFixed(2)), period_s: '600', noise_sd: '0.1', null_pct: '0' }
}

function initialForm(types: DeviceTypeFields | undefined, cfg?: SimConfig): Form {
  const fields: Record<string, FieldRow> = {}
  const constants: Record<string, string> = {}
  for (const f of types?.fields ?? []) {
    if (f.numeric) {
      const c = cfg?.fields.find((x) => x.name === f.name)
      fields[f.name] = c
        ? { on: true, base: String(c.base), amplitude: String(c.amplitude ?? 0), period_s: String(c.period_s ?? 600), noise_sd: String(c.noise_sd ?? 0), null_pct: String((c.null_rate ?? 0) * 100) }
        : { ...blankRow(f.minimum, f.maximum), on: !cfg && f.required }
    } else if (f.enum?.length) {
      const v = cfg?.constants?.[f.name]
      constants[f.name] = v === undefined ? (f.required ? String(f.enum[0]) : '') : String(v)
    }
  }
  if (!cfg && !Object.values(fields).some((r) => r.on)) {
    const first = Object.keys(fields)[0]
    if (first) fields[first]!.on = true
  }
  return {
    rate_hz: String(cfg?.rate_hz ?? 1), time_source: cfg?.time_source ?? 'NTP', clock_offset_s: String(cfg?.clock_offset_s ?? 0),
    fields, constants,
    gap_pct: String((cfg?.gap_rate ?? 0) * 100), dup_pct: String((cfg?.duplicate_rate ?? 0) * 100),
    reboot_min: cfg?.reboot_every_s ? String(cfg.reboot_every_s / 60) : '', outage_min: cfg?.outage_every_s ? String(cfg.outage_every_s / 60) : '',
    outage_s: String(cfg?.outage_duration_s ?? 20), seed: String(cfg?.seed ?? 0),
  }
}

function toConfig(f: Form): SimConfig {
  const fields: SimField[] = Object.entries(f.fields).filter(([, r]) => r.on).map(([name, r]) => ({
    name, base: n(r.base), amplitude: n(r.amplitude) || 0, period_s: n(r.period_s) || 600, noise_sd: n(r.noise_sd) || 0, null_rate: (n(r.null_pct) || 0) / 100, decimals: 3,
  }))
  const constants = Object.fromEntries(Object.entries(f.constants).filter(([, v]) => v !== ''))
  return {
    rate_hz: n(f.rate_hz), time_source: f.time_source, clock_offset_s: n(f.clock_offset_s) || 0, fields, constants,
    gap_rate: (n(f.gap_pct) || 0) / 100, duplicate_rate: (n(f.dup_pct) || 0) / 100,
    reboot_every_s: f.reboot_min ? n(f.reboot_min) * 60 : null, outage_every_s: f.outage_min ? n(f.outage_min) * 60 : null,
    outage_duration_s: n(f.outage_s) || 20, seed: Math.trunc(n(f.seed) || 0), firmware: 'sim-1.0',
  }
}

function formErrors(f: Form): string[] {
  const e: string[] = []
  const r = n(f.rate_hz)
  if (!(r >= 0.01 && r <= 5)) e.push('El ritmo va de 0,01 a 5 muestras por segundo.')
  if (!Object.values(f.fields).some((x) => x.on)) e.push('Activa al menos un campo.')
  for (const [k, x] of Object.entries(f.fields)) if (x.on && [x.base, x.amplitude, x.period_s, x.noise_sd, x.null_pct].some((v) => v !== '' && Number.isNaN(n(v)))) e.push(`${k}: hay un número no válido.`)
  if (n(f.gap_pct) > 50 || n(f.dup_pct) > 50) e.push('Huecos y duplicados: como mucho 50 %.')
  if (f.reboot_min && n(f.reboot_min) < 0.5) e.push('Reinicio: cada 0,5 min como mínimo.')
  if (f.outage_min && n(f.outage_min) < 0.5) e.push('Cortes de red: cada 0,5 min como mínimo.')
  return e
}

/** Vista previa: la misma onda que genera el servicio (seno + ruido), 120 muestras. */
function Preview({ row, rate }: { row: FieldRow; rate: number }) {
  const pts = useMemo(() => {
    let seed = 7
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647)
    const gauss = () => Math.sqrt(-2 * Math.log(rnd() || 1e-9)) * Math.cos(2 * Math.PI * rnd())
    const N = 120, dt = 1 / (rate || 1)
    return Array.from({ length: N }, (_, i) => {
      if (n(row.null_pct) > 0 && rnd() * 100 < n(row.null_pct)) return null
      return n(row.base) + n(row.amplitude) * Math.sin((2 * Math.PI * i * dt) / (n(row.period_s) || 600)) + (n(row.noise_sd) || 0) * gauss()
    })
  }, [row, rate])
  const vals = pts.filter((p): p is number => p !== null && Number.isFinite(p))
  if (!vals.length) return <svg className="spark" viewBox="0 0 240 44" aria-hidden="true" />
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1
  let d = ''
  pts.forEach((p, i) => {
    if (p === null) return
    const x = (i / (pts.length - 1)) * 236 + 2, y = 40 - ((p - lo) / span) * 36
    d += `${d && pts[i - 1] !== null ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`
  })
  return (
    <svg className="spark" viewBox="0 0 240 44" role="img" aria-label={`Vista previa: de ${lo.toFixed(2)} a ${hi.toFixed(2)} en ${(120 / (rate || 1)).toFixed(0)} s`}>
      <path d={d} fill="none" stroke="var(--color-cool)" strokeWidth="1.3" />
    </svg>
  )
}

function SimForm({ types, initial, onSubmit, pending, error, submitLabel, children }: {
  types: DeviceTypeFields; initial: Form; onSubmit: (c: SimConfig) => void; pending: boolean; error: unknown; submitLabel: string; children?: React.ReactNode
}) {
  const [f, setF] = useState<Form>(initial)
  const [tried, setTried] = useState(false)
  const errs = formErrors(f)
  const row = (name: string, patch: Partial<FieldRow>) => setF((x) => ({ ...x, fields: { ...x.fields, [name]: { ...x.fields[name]!, ...patch } } }))
  const meta = Object.fromEntries(types.fields.map((x) => [x.name, x]))
  return (
    <form className="stack" noValidate onSubmit={(e) => { e.preventDefault(); setTried(true); if (!errs.length) onSubmit(toConfig(f)) }}>
      {children}
      <fieldset className="sim-fields">
        <legend>Campos de <span className="m">data</span></legend>
        {Object.entries(f.fields).map(([name, r]) => (
          <div key={name} className="sim-field" data-on={r.on}>
            <label className="check">
              <input type="checkbox" checked={r.on} onChange={(e) => row(name, { on: e.target.checked })} />
              <span className="m">{name}</span>
              <span className="muted xs">{meta[name]?.minimum != null || meta[name]?.maximum != null ? `rango ${meta[name]?.minimum ?? '−∞'} … ${meta[name]?.maximum ?? '∞'}` : ''}{meta[name]?.nullable ? ' · admite null' : ''}</span>
            </label>
            {r.on && (
              <>
                <div className="sim-grid">
                  {([['base', 'Base'], ['amplitude', 'Amplitud'], ['period_s', 'Periodo de la onda (s)'], ['noise_sd', 'Ruido (desv. típica)'], ['null_pct', '% de nulos']] as const).map(([k, label]) => (
                    <div className="field" key={k}>
                      <label htmlFor={`${name}-${k}`}>{label}</label>
                      <input id={`${name}-${k}`} className="input m" inputMode="decimal" value={r[k]} onChange={(e) => row(name, { [k]: e.target.value })} disabled={k === 'null_pct' && !meta[name]?.nullable} />
                    </div>
                  ))}
                </div>
                <Preview row={r} rate={n(f.rate_hz)} />
              </>
            )}
          </div>
        ))}
        {Object.entries(f.constants).map(([name, v]) => (
          <div className="field" key={name}>
            <label htmlFor={`c-${name}`}>Constante <span className="m">{name}</span></label>
            <select id={`c-${name}`} className="select" value={v} onChange={(e) => setF((x) => ({ ...x, constants: { ...x.constants, [name]: e.target.value } }))}>
              {!meta[name]?.required && <option value="">No enviar</option>}
              {(meta[name]?.enum ?? []).map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
            </select>
          </div>
        ))}
      </fieldset>
      <div className="form-grid">
        <div className="field"><label htmlFor="rate">Muestras por segundo</label><input id="rate" className="input m" inputMode="decimal" value={f.rate_hz} onChange={(e) => setF({ ...f, rate_hz: e.target.value })} /><span className="hint">De 0,01 a 5 Hz. El broker gratuito admite pocos nodos a 1 Hz.</span></div>
        <div className="field">
          <label htmlFor="ts">Reloj del nodo</label>
          <select id="ts" className="select" value={f.time_source} onChange={(e) => setF({ ...f, time_source: e.target.value as Form['time_source'] })}>
            <option value="NTP">NTP (sincronizado)</option><option value="ESTIMATED">Estimado (con deriva)</option><option value="NONE">Sin reloj</option>
          </select>
        </div>
        {f.time_source === 'ESTIMATED' && <div className="field"><label htmlFor="off">Desfase del reloj (s)</label><input id="off" className="input m" inputMode="decimal" value={f.clock_offset_s} onChange={(e) => setF({ ...f, clock_offset_s: e.target.value })} /></div>}
      </div>
      <fieldset className="sim-chaos">
        <legend>Fallos a propósito</legend>
        <div className="form-grid">
          <div className="field"><label htmlFor="gap">% de huecos</label><input id="gap" className="input m" inputMode="decimal" value={f.gap_pct} onChange={(e) => setF({ ...f, gap_pct: e.target.value })} /><span className="hint">Muestras tomadas que nunca se envían (GAP).</span></div>
          <div className="field"><label htmlFor="dup">% de reenvíos</label><input id="dup" className="input m" inputMode="decimal" value={f.dup_pct} onChange={(e) => setF({ ...f, dup_pct: e.target.value })} /><span className="hint">La misma observación otra vez (DUPLICATED).</span></div>
          <div className="field"><label htmlFor="rb">Reiniciar cada (min)</label><input id="rb" className="input m" inputMode="decimal" value={f.reboot_min} onChange={(e) => setF({ ...f, reboot_min: e.target.value })} placeholder="nunca" /><span className="hint">Nuevo boot_counter, secuencia desde 0.</span></div>
          <div className="field"><label htmlFor="ou">Cortar la red cada (min)</label><input id="ou" className="input m" inputMode="decimal" value={f.outage_min} onChange={(e) => setF({ ...f, outage_min: e.target.value })} placeholder="nunca" /><span className="hint">Acumula y reenvía como BACKLOG.</span></div>
          {f.outage_min && <div className="field"><label htmlFor="os">Duración del corte (s)</label><input id="os" className="input m" inputMode="decimal" value={f.outage_s} onChange={(e) => setF({ ...f, outage_s: e.target.value })} /></div>}
          <div className="field"><label htmlFor="seed">Semilla</label><input id="seed" className="input m" inputMode="numeric" value={f.seed} onChange={(e) => setF({ ...f, seed: e.target.value })} /><span className="hint">Misma semilla, misma serie.</span></div>
        </div>
      </fieldset>
      {tried && errs.length > 0 && <Notice tone="bad">{errs.join(' ')}</Notice>}
      {error ? <ErrorState error={error} /> : null}
      <div><button className="btn btn--primary" type="submit" disabled={pending}>{pending ? 'Guardando…' : submitLabel}</button></div>
    </form>
  )
}

function stateChip(s: Simulation) {
  if (s.node_status === 'retired') return <span className="chip chip--muted">Dado de baja</span>
  if (s.report.state === 'error') return <span className="chip chip--bad">Error</span>
  if (s.desired_state === 'stopped') return <span className="chip chip--muted">Detenido</span>
  if (s.report.state === 'running' && s.report.config_revision === s.config_revision) {
    return s.report.error ? <span className="chip chip--warn">Sin broker</span> : <span className="chip chip--ok"><span className="pulse" aria-hidden="true" />Publicando</span>
  }
  return <span className="chip chip--warn">Arrancando…</span>
}

function SimCard({ s, canWrite }: { s: Simulation; canWrite: boolean }) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const fields = useQuery({ queryKey: ['type-fields', s.device_type_id, s.device_type_version], queryFn: () => onboardingApi.typeFields(s.device_type_id, s.device_type_version), enabled: editing })
  const m = useMutation({
    mutationFn: (body: { desired_state?: 'running' | 'stopped'; config?: SimConfig }) => onboardingApi.updateSimulation(s.node_id, { expected_revision: s.config_revision, ...body }),
    onSuccess: () => { setEditing(false); void qc.invalidateQueries({ queryKey: ['simulations'] }) },
  })
  const r = s.report
  const stale = r.reported_at && Date.now() - new Date(r.reported_at).getTime() > 30_000
  return (
    <li className="panel sim-card">
      <div className="sim-card-head">
        <DeviceArt platform="simulated" size={56} />
        <div style={{ minWidth: 0 }}>
          <div className="flex items-center gap-2 flex-wrap">
            <Link className="mono-id link" to={`/nodos/${s.node_id}`}>{s.node_id}</Link>
            {stateChip(s)}
          </div>
          <p className="small muted">{s.alias ?? 'Sin alias'} · {s.device_type_id} v{s.device_type_version} · {s.config.rate_hz} Hz · reloj {s.config.time_source} · {s.config.fields.map((f) => f.name).join(', ')}</p>
        </div>
        {canWrite && s.node_status === 'active' && (
          <div className="flex gap-2 flex-wrap sim-actions">
            {s.desired_state === 'running'
              ? <button className="btn btn--sm" onClick={() => m.mutate({ desired_state: 'stopped' })} disabled={m.isPending}>Detener</button>
              : <button className="btn btn--sm btn--primary" onClick={() => m.mutate({ desired_state: 'running' })} disabled={m.isPending}>Arrancar</button>}
            <button className="btn btn--quiet btn--sm" onClick={() => setEditing((e) => !e)}>{editing ? 'Cerrar' : 'Configurar'}</button>
          </div>
        )}
      </div>
      <dl className="sim-stats">
        <div><dt>Arranque</dt><dd className="m">{r.boot_counter ?? '—'}</dd></div>
        <div><dt>Última secuencia</dt><dd className="m">{r.sample_sequence ?? '—'}</dd></div>
        <div><dt>Confirmadas (PUBACK)</dt><dd className="m">{r.published ?? '—'}</dd></div>
        <div><dt>En backlog</dt><dd className="m">{r.pending ?? '—'}</dd></div>
        <div><dt>Revisión</dt><dd className="m">{s.config_revision}</dd></div>
        <div><dt>Informe del servicio</dt><dd>{r.reported_at ? <When iso={r.reported_at} rel /> : 'aún ninguno'}</dd></div>
      </dl>
      {(r.error || stale) && <div className="sim-msg"><Notice tone="warn">{r.error ?? 'El servicio simulator/ no informa desde hace más de 30 s. ¿Está en marcha?'}</Notice></div>}
      {m.isError && <div className="sim-msg"><ErrorState error={m.error} /></div>}
      {editing && (
        <div className="panel-body rule-top">
          {fields.data ? (
            <SimForm types={fields.data} initial={initialForm(fields.data, s.config)} pending={m.isPending} error={null} submitLabel="Guardar (reinicia el nodo)" onSubmit={(config) => m.mutate({ config })}>
              <p className="muted small">Cambiar la configuración sube la revisión y el nodo se reinicia: nuevo <span className="m">boot_counter</span>, como un equipo reprogramado.</p>
            </SimForm>
          ) : <SkeletonRows rows={3} />}
        </div>
      )}
    </li>
  )
}

export function SimulatorPage() {
  const { tenant } = useAuth()
  const canWrite = useCanWrite()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const creating = params.get('nuevo') === '1'
  const sims = useQuery({ queryKey: ['simulations', tenant?.tenant_id], queryFn: () => onboardingApi.simulations(tenant!.tenant_id), enabled: !!tenant, refetchInterval: 3000 })
  const types = useQuery({ queryKey: ['device-types'], queryFn: api.deviceTypes })
  const [type, setType] = useState('')
  const [nodeId, setNodeId] = useState('')
  const [alias, setAlias] = useState('')
  const [idTried, setIdTried] = useState(false)
  useEffect(() => { if (!type && types.data?.[0]) setType(`${types.data[0].device_type_id}@${types.data[0].version}`) }, [types.data, type])
  const [tid, tv] = type ? [type.split('@')[0]!, Number(type.split('@')[1])] : ['', 0]
  const fields = useQuery({ queryKey: ['type-fields', tid, tv], queryFn: () => onboardingApi.typeFields(tid, tv), enabled: !!tid })
  const create = useMutation({
    mutationFn: (config: SimConfig) => onboardingApi.createSimulation(tenant!.tenant_id, { node_id: nodeId, alias: alias.trim() || null, device_type_id: tid, device_type_version: tv, config, start: true }),
    onSuccess: () => { setNodeId(''); setAlias(''); setParams({}); void qc.invalidateQueries({ queryKey: ['simulations'] }); void qc.invalidateQueries({ queryKey: ['nodes'] }) },
  })
  const list = sims.data ?? []
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Simulador</h1>
          <p>Nodos sin hardware que publican por el broker real: pasan por el worker y quedan en la base de datos como cualquier otro, marcados como simulados. Sirven para probar gráficas, alertas e integridad.</p>
        </div>
        {canWrite && !creating && <button className="btn btn--primary" onClick={() => setParams({ nuevo: '1' })}>Nuevo nodo simulado</button>}
      </div>

      {creating && (
        <section className="panel panel-body" aria-labelledby="new-h" style={{ marginBottom: 24 }}>
          <div className="flex items-center gap-3 wrap" style={{ justifyContent: 'space-between' }}>
            <h2 id="new-h" className="h-small">Nuevo nodo simulado</h2>
            <button className="btn btn--quiet btn--sm" onClick={() => setParams({})}>Cancelar</button>
          </div>
          <div className="form-grid" style={{ margin: '12px 0 20px' }}>
            <div className="field">
              <label htmlFor="sim-id">Identificador</label>
              <input id="sim-id" className="input m" value={nodeId} onChange={(e) => setNodeId(e.target.value.toLowerCase())} placeholder="sim-camara-01" aria-invalid={idTried && !SLUG.test(nodeId)} onBlur={() => setIdTried(true)} />
              <span className={idTried && !SLUG.test(nodeId) ? 'err' : 'hint'}>{idTried && !SLUG.test(nodeId) ? 'De 3 a 64: minúsculas, dígitos y guiones.' : 'Permanente, como el de un nodo físico.'}</span>
            </div>
            <div className="field"><label htmlFor="sim-alias">Alias</label><input id="sim-alias" className="input" value={alias} onChange={(e) => setAlias(e.target.value)} maxLength={120} placeholder="Cámara fría simulada" /></div>
            <div className="field span-2">
              <label htmlFor="sim-type">Tipo de dispositivo</label>
              <select id="sim-type" className="select" value={type} onChange={(e) => setType(e.target.value)}>
                {(types.data ?? []).map((t) => <option key={`${t.device_type_id}@${t.version}`} value={`${t.device_type_id}@${t.version}`}>{t.device_type_id} v{t.version}</option>)}
              </select>
              <span className="hint">Los campos simulados salen de su esquema; la API rechaza una configuración que el worker no aceptaría.</span>
            </div>
          </div>
          {fields.data ? (
            <SimForm key={type} types={fields.data} initial={initialForm(fields.data)} pending={create.isPending} error={create.error} submitLabel="Crear y arrancar"
              onSubmit={(c) => { setIdTried(true); if (SLUG.test(nodeId)) create.mutate(c) }} />
          ) : fields.isError ? <ErrorState error={fields.error} /> : <SkeletonRows rows={4} />}
        </section>
      )}

      {sims.isLoading ? <SkeletonRows rows={3} /> : sims.isError ? <ErrorState error={sims.error} retry={() => void sims.refetch()} /> : list.length === 0 ? (
        <Empty title="Aún no hay nodos simulados" action={canWrite ? <button className="btn btn--primary" onClick={() => setParams({ nuevo: '1' })}>Crear el primero</button> : undefined}>
          Un nodo simulado genera una onda con ruido, nulos, huecos, reinicios y cortes de red a tu gusto, y la publica con el contrato v1.
        </Empty>
      ) : (
        <ul className="sim-list">{list.map((s) => <SimCard key={s.node_id} s={s} canWrite={canWrite} />)}</ul>
      )}
    </div>
  )
}
