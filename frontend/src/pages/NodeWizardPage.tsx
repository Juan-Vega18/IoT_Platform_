// Asistente de alta de un nodo en cinco pasos. Al final, en una sola transacción: nodo,
// ficha v1 (con foto), credencial MQTT de un solo uso. Luego, el kit y el validador en vivo.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type ChangeEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { api } from '../api/endpoints'
import { fileToBase64, onboardingApi, type NodeOnboarded } from '../api/onboarding'
import { useAuth, useCanWrite } from '../auth/AuthProvider'
import { ConnectionKit } from '../components/ConnectionKit'
import { ContractChecker } from '../components/ContractChecker'
import { DeviceArt, PLATFORMS, platformLabel } from '../components/DeviceArt'
import { MAX_PHOTO, PHOTO_TYPES } from '../components/PhotoImg'
import { HardwareFields, PlaceFields, SamplingFields, SensorFields } from '../components/ProfileFields'
import { ErrorState, Notice } from '../components/States'
import { CLOCK_LABEL, CONN_LABEL, DEFAULTS, POWER_LABEL, QUALITY_LABEL, emptyForm, formErrors, toProfile, type ProfileForm } from '../lib/profileForm'
import '../styles/onboarding.css'

const SLUG = /^[a-z0-9][a-z0-9-]{2,63}$/
const STEPS = ['Plataforma', 'Identidad', 'Sensores', 'Lugar y red', 'Muestreo y revisión'] as const

export function NodeWizardPage() {
  const { tenant } = useAuth()
  const canWrite = useCanWrite()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const step = Math.min(Math.max(Number(params.get('paso') ?? '1') - 1, 0), STEPS.length - 1)
  const go = (i: number) => setParams((p) => { p.set('paso', String(i + 1)); return p }, { replace: false })

  const types = useQuery({ queryKey: ['device-types'], queryFn: api.deviceTypes })
  const [form, setForm] = useState<ProfileForm>(emptyForm)
  const set = (patch: Partial<ProfileForm>) => setForm((f) => ({ ...f, ...patch }))
  const [nodeId, setNodeId] = useState('')
  const [alias, setAlias] = useState('')
  const [type, setType] = useState('')
  const [boot, setBoot] = useState('0')
  const [photo, setPhoto] = useState<File | null>(null)
  const [photoUrl, setPhotoUrl] = useState<string | null>(null)
  const [photoErr, setPhotoErr] = useState<string | null>(null)
  const [tried, setTried] = useState<boolean[]>(STEPS.map(() => false))
  const [done, setDone] = useState<NodeOnboarded | null>(null)

  useEffect(() => {
    if (!photo) return setPhotoUrl(null)
    const u = URL.createObjectURL(photo)
    setPhotoUrl(u)
    return () => URL.revokeObjectURL(u)
  }, [photo])

  const [typeId, typeVersion] = type ? [type.split('@')[0]!, Number(type.split('@')[1])] : ['', 0]
  const fields = useQuery({
    queryKey: ['type-fields', typeId, typeVersion],
    queryFn: () => onboardingApi.typeFields(typeId, typeVersion),
    enabled: !!typeId,
  })
  const suggestions = useMemo(() => (fields.data?.fields ?? []).filter((f) => f.numeric).map((f) => ({ name: f.name })), [fields.data])

  const profileErrors = formErrors(form)
  const idErrors: Record<string, string> = {}
  if (!SLUG.test(nodeId)) idErrors.node_id = 'De 3 a 64 caracteres: minúsculas, dígitos y guiones; empieza por letra o dígito.'
  if (!type) idErrors.type = 'Elige el tipo de dispositivo.'
  if (!/^\d+$/.test(boot)) idErrors.boot = 'Un entero mayor o igual que 0.'
  const stepErrors = [
    { ...(profileErrors.platform ? { platform: profileErrors.platform } : {}), ...(photoErr ? { photo: photoErr } : {}) },
    idErrors,
    Object.fromEntries(Object.entries(profileErrors).filter(([k]) => k.startsWith('sensor.'))),
    Object.fromEntries(Object.entries(profileErrors).filter(([k]) => ['latitude', 'longitude', 'rssi', 'battery_mah'].includes(k))),
    profileErrors.period_s ? { period_s: profileErrors.period_s } : {},
  ]
  const shown = (i: number) => (tried[i] ? stepErrors[i]! : {})

  const m = useMutation({
    mutationFn: async () => {
      const body = {
        node: { node_id: nodeId, alias: alias.trim() || undefined, device_type_id: typeId, device_type_version: typeVersion, initial_boot_counter: Number(boot) },
        profile: toProfile(form),
        photo: photo ? { content_type: photo.type as 'image/jpeg', data_base64: await fileToBase64(photo) } : undefined,
      }
      return onboardingApi.onboard(tenant!.tenant_id, body)
    },
    onSuccess: (r) => {
      setDone(r)
      void qc.invalidateQueries({ queryKey: ['nodes'] })
      window.scrollTo({ top: 0 })
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) go(1)
    },
  })

  function next() {
    setTried((t) => t.map((v, i) => (i === step ? true : v)))
    if (Object.keys(stepErrors[step]!).length) return
    if (step < STEPS.length - 1) go(step + 1)
    else m.mutate()
  }

  function pickPlatform(id: ProfileForm['platform']) {
    setForm((f) => {
      const prev = (DEFAULTS[f.platform] ?? {}) as Record<string, unknown>
      const nextD = (DEFAULTS[id] ?? {}) as Record<string, unknown>
      const blank = emptyForm() as unknown as Record<string, unknown>
      const out = { ...f, platform: id } as unknown as Record<string, unknown>
      const cur = f as unknown as Record<string, unknown>
      for (const k of new Set([...Object.keys(prev), ...Object.keys(nextD)])) {
        // Solo se reemplaza lo que el usuario no escribió (vacío o el valor por defecto anterior).
        if (cur[k] === '' || cur[k] === prev[k] || cur[k] === blank[k]) out[k] = nextD[k] ?? blank[k]
      }
      return out as unknown as ProfileForm
    })
  }

  function onPhoto(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0] ?? null
    setPhotoErr(null)
    if (f && !PHOTO_TYPES.includes(f.type)) return setPhotoErr('Solo JPEG, PNG o WebP.')
    if (f && f.size > MAX_PHOTO) return setPhotoErr('La foto supera 2 MiB; redúcela antes de subirla.')
    setPhoto(f)
  }

  if (!canWrite) {
    return (
      <div className="page">
        <h1>Registrar nodo</h1>
        <div style={{ marginTop: 16 }}><Notice tone="warn">Tu rol en {tenant?.name} es de lectura. Pide a un owner u operator que registre el nodo.</Notice></div>
      </div>
    )
  }

  if (done) return <Done r={done} platform={form.platform} />

  const conflict = m.error instanceof ApiError && m.error.status === 409 ? m.error.problem.detail : null

  return (
    <div className="page">
      <p><Link className="link small" to="/nodos">Nodos</Link></p>
      <div className="page-head" style={{ marginTop: 8 }}>
        <div>
          <h1>Registrar nodo</h1>
          <p>Cualquier equipo que hable MQTT puede publicar aquí. La ficha queda versionada: cada cambio posterior es una versión nueva con autor y fecha.</p>
        </div>
      </div>

      <ol className="wizard-steps" aria-label="Pasos">
        {STEPS.map((s, i) => (
          <li key={s} aria-current={i === step ? 'step' : undefined} data-done={i < step}>
            <button type="button" onClick={() => i < step && go(i)} disabled={i > step}>
              <span className="n">{i + 1}</span>
              <span className="t">{s}</span>
            </button>
          </li>
        ))}
      </ol>

      <div className="split">
        <form className="panel panel-body" onSubmit={(e) => { e.preventDefault(); next() }} noValidate>
          {step === 0 && (
            <div className="stack">
              <fieldset className="platforms">
                <legend>¿Qué placa es?</legend>
                {PLATFORMS.map((p) => (
                  <label key={p.id} className="platform-card" data-on={form.platform === p.id}>
                    <input type="radio" name="platform" value={p.id} checked={form.platform === p.id} onChange={() => pickPlatform(p.id)} />
                    <DeviceArt platform={p.id} size={84} />
                    <span className="pl">{p.label}</span>
                    <span className="ph">{p.hint}</span>
                  </label>
                ))}
              </fieldset>
              {shown(0).platform && <span className="err">{shown(0).platform}</span>}
              <div className="photo-pick">
                <div className="photo-preview">
                  {photoUrl ? <img src={photoUrl} alt="Foto del nodo elegida" /> : <DeviceArt platform={form.platform || 'other'} size={120} />}
                </div>
                <div className="field">
                  <label htmlFor="photo">Foto del nodo instalado <span className="muted">(opcional)</span></label>
                  <input id="photo" type="file" accept={PHOTO_TYPES.join(',')} onChange={onPhoto} className="file" />
                  <span className={photoErr ? 'err' : 'hint'}>{photoErr ?? 'JPEG, PNG o WebP de hasta 2 MiB. Ayuda a reconocerlo en el sitio; sin foto se usa el dibujo de la plataforma.'}</span>
                  {photo && <button type="button" className="btn btn--quiet btn--sm" onClick={() => setPhoto(null)}>Quitar la foto</button>}
                </div>
              </div>
            </div>
          )}

          {step === 1 && (
            <div className="stack">
              <div className="form-grid">
                <div className="field span-2">
                  <label htmlFor="node_id">Identificador del nodo</label>
                  <input id="node_id" className="input m" value={nodeId} onChange={(e) => setNodeId(e.target.value.toLowerCase())} placeholder="lab-a-env-004" aria-invalid={!!(shown(1).node_id || conflict)} autoComplete="off" spellCheck={false} />
                  <span className={shown(1).node_id || conflict ? 'err' : 'hint'}>{conflict ?? shown(1).node_id ?? 'Es el node.id que enviará el firmware. Permanente: no se cambia ni se reutiliza.'}</span>
                </div>
                <div className="field span-2">
                  <label htmlFor="alias">Alias</label>
                  <input id="alias" className="input" value={alias} onChange={(e) => setAlias(e.target.value)} placeholder="Dónde está o qué mide" maxLength={120} />
                  <span className="hint">Opcional. Se puede cambiar después.</span>
                </div>
                <div className="field">
                  <label htmlFor="type">Tipo de dispositivo</label>
                  {types.isError ? <ErrorState error={types.error} retry={() => void types.refetch()} /> : (
                    <select id="type" className="select" value={type} onChange={(e) => setType(e.target.value)} aria-invalid={!!shown(1).type} disabled={types.isLoading}>
                      <option value="">{types.isLoading ? 'Cargando…' : 'Elige uno'}</option>
                      {(types.data ?? []).map((t) => <option key={`${t.device_type_id}@${t.version}`} value={`${t.device_type_id}@${t.version}`}>{t.device_type_id} v{t.version}</option>)}
                    </select>
                  )}
                  <span className={shown(1).type ? 'err' : 'hint'}>{shown(1).type ?? <>Define qué esquema se exige a <span className="m">data</span>.</>}</span>
                </div>
                <div className="field">
                  <label htmlFor="boot">Primer arranque esperado</label>
                  <input id="boot" className="input m" inputMode="numeric" value={boot} onChange={(e) => setBoot(e.target.value)} aria-invalid={!!shown(1).boot} />
                  <span className={shown(1).boot ? 'err' : 'hint'}>{shown(1).boot ?? 'Si el nodo ya tiene historia, su boot_counter actual.'}</span>
                </div>
              </div>
              <h2 className="h-small">Hardware · {platformLabel(form.platform)}</h2>
              <HardwareFields form={form} set={set} errors={{}} />
            </div>
          )}

          {step === 2 && <SensorFields form={form} set={set} errors={shown(2)} fieldSuggestions={suggestions} />}
          {step === 3 && <PlaceFields form={form} set={set} errors={shown(3)} />}
          {step === 4 && (
            <div className="stack">
              <SamplingFields form={form} set={set} errors={shown(4)} />
              <Review form={form} nodeId={nodeId} alias={alias} type={type} boot={boot} hasPhoto={!!photo} />
            </div>
          )}

          {m.isError && !conflict && <div style={{ marginTop: 16 }}><ErrorState error={m.error} /></div>}
          <div className="wizard-nav">
            {step > 0 ? <button type="button" className="btn" onClick={() => go(step - 1)}>Atrás</button> : <Link className="btn btn--quiet" to="/nodos">Cancelar</Link>}
            <button className="btn btn--primary" type="submit" disabled={m.isPending}>
              {step < STEPS.length - 1 ? 'Continuar' : m.isPending ? 'Registrando…' : 'Registrar y obtener credenciales'}
            </button>
          </div>
        </form>

        <aside className="panel">
          <div className="panel-head"><h2>Lo que publicará</h2></div>
          <div className="panel-body aside-art"><DeviceArt platform={form.platform || 'other'} size={150} /></div>
          <dl className="kv panel-body">
            <dt>Topic</dt>
            <dd className="m" style={{ wordBreak: 'break-all' }}>iot/v1/{tenant?.tenant_id ?? '{tenant}'}/{nodeId || '{node_id}'}/telemetry</dd>
            <dt>QoS</dt>
            <dd>1, con sesión persistente; client id = node_id</dd>
            <dt>Identidad</dt>
            <dd><span className="m">({nodeId || 'node_id'}, boot_counter, sample_sequence)</span></dd>
            <dt>Primer mensaje</dt>
            <dd><span className="m">boot_counter ≥ {/^\d+$/.test(boot) ? boot : 0}</span>, <span className="m">sample_sequence</span> 0</dd>
          </dl>
          <div className="panel-body rule-top">
            <p className="muted small">Al terminar se emite una credencial MQTT que se muestra una sola vez, con el código listo para tu placa y un validador para probar el primer mensaje.</p>
          </div>
        </aside>
      </div>
    </div>
  )
}

function Review({ form, nodeId, alias, type, boot, hasPhoto }: { form: ProfileForm; nodeId: string; alias: string; type: string; boot: string; hasPhoto: boolean }) {
  const p = toProfile(form)
  const rows: [string, string][] = [
    ['Nodo', `${nodeId}${alias ? ` · ${alias}` : ''}`],
    ['Tipo', type.replace('@', ' v')],
    ['Primer arranque', boot],
    ['Plataforma', [platformLabel(form.platform), p.hardware.board, p.hardware.mcu_model, p.hardware.mcu_revision].filter(Boolean).join(' · ')],
    ['Firmware esperado', p.hardware.firmware_version ?? '—'],
    ['Sensores', p.sensors?.length ? p.sensors.map((s) => `${s.model}${s.field ? ` → ${s.field}` : ''}${s.unit ? ` (${s.unit})` : ''}`).join(', ') : '—'],
    ['Lugar', [p.location?.site, p.location?.room].filter(Boolean).join(' · ') || '—'],
    ['Red', `${CONN_LABEL[p.connectivity.kind]} · ${QUALITY_LABEL[p.connectivity.network_quality ?? 'unknown']}${p.connectivity.network_name ? ` · ${p.connectivity.network_name}` : ''}`],
    ['Energía', `${POWER_LABEL[p.power?.source ?? 'other']}${p.power?.has_backup ? ' con respaldo' : ''}`],
    ['Muestreo', `cada ${(p.sampling?.period_ms ?? 0) / 1000} s · ${CLOCK_LABEL[p.sampling?.clock_source ?? 'NONE']}`],
    ['Foto', hasPhoto ? 'Sí' : 'No (se usa el dibujo)'],
  ]
  return (
    <section aria-labelledby="rev-h" className="review">
      <h2 id="rev-h" className="h-small">Revisión</h2>
      <dl className="kv">
        {rows.map(([k, v]) => <div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd>{v}</dd></div>)}
      </dl>
    </section>
  )
}

function Done({ r, platform }: { r: NodeOnboarded; platform: string }) {
  const kit = useQuery({ queryKey: ['kit', r.node.node_id], queryFn: () => onboardingApi.kit(r.node.node_id) })
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Nodo <span className="m">{r.node.node_id}</span> registrado</h1>
          <p>Ficha v{r.profile.version} guardada. Graba la credencial ahora: la contraseña no se vuelve a mostrar.</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Link className="btn" to={`/nodos/${r.node.node_id}/ficha`}>Ver la ficha</Link>
          <Link className="btn btn--primary" to={`/nodos/${r.node.node_id}`}>Abrir el nodo</Link>
        </div>
      </div>
      <div className="stack">
        <ConnectionKit nodeId={r.node.node_id} password={r.mqtt.password} platform={platform} />
        <h2 className="section-title">Validar el primer mensaje</h2>
        {kit.data && <ContractChecker nodeId={r.node.node_id} initial={JSON.stringify(kit.data.example_payload, null, 2)} />}
      </div>
    </div>
  )
}
