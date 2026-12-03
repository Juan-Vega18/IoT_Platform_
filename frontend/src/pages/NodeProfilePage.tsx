// Ficha del nodo: foto, datos técnicos versionados (con historial y edición), kit de conexión
// y validador del contrato. La vista activa va en la URL (?vista=ficha|conexion|validar).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ChangeEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { api } from '../api/endpoints'
import { onboardingApi, type NodeProfile } from '../api/onboarding'
import { useCanWrite } from '../auth/AuthProvider'
import { CopyButton, When } from '../components/Bits'
import { ConnectionKit } from '../components/ConnectionKit'
import { ContractChecker } from '../components/ContractChecker'
import { platformLabel } from '../components/DeviceArt'
import { MAX_PHOTO, PHOTO_TYPES, PhotoImg } from '../components/PhotoImg'
import { HardwareFields, PlaceFields, SamplingFields, SensorFields } from '../components/ProfileFields'
import { Empty, ErrorState, Notice, SkeletonBlock } from '../components/States'
import { CLOCK_LABEL, CONN_LABEL, POWER_LABEL, QUALITY_LABEL, emptyForm, formErrors, fromProfile, toProfile, type ProfileForm } from '../lib/profileForm'
import '../styles/onboarding.css'

type View = 'ficha' | 'conexion' | 'validar'

export function NodeProfilePage() {
  const { nodeId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const view = (['ficha', 'conexion', 'validar'].includes(params.get('vista') ?? '') ? params.get('vista') : 'ficha') as View
  const node = useQuery({ queryKey: ['node', nodeId], queryFn: () => api.node(nodeId) })
  const versions = useQuery({ queryKey: ['profile-versions', nodeId], queryFn: () => onboardingApi.profileVersions(nodeId) })
  const kit = useQuery({ queryKey: ['kit', nodeId], queryFn: () => onboardingApi.kit(nodeId), enabled: view === 'validar' })
  const current = versions.data?.[0]
  const platform = current?.profile.hardware.platform ?? 'other'
  const simulated = platform === 'simulated'

  if (node.isError) return <div className="page"><ErrorState error={node.error} retry={() => void node.refetch()} /></div>
  const tab = (v: View, label: string) => (
    <Link to={`?vista=${v}`} aria-current={view === v ? 'page' : undefined} onClick={(e) => { e.preventDefault(); setParams({ vista: v }) }}>{label}</Link>
  )
  return (
    <div className="page">
      <p><Link className="link small" to={`/nodos/${nodeId}`}>Nodo {nodeId}</Link></p>
      <div className="page-head" style={{ marginTop: 8 }}>
        <div>
          <h1>Ficha de <span className="mono-id">{nodeId}</span></h1>
          <p>
            {node.data?.alias ?? 'Sin alias'} · {platformLabel(current?.profile.hardware.platform)}
            {current && <> · versión {current.version}, <When iso={current.created_at} rel /></>}
          </p>
        </div>
        {simulated && <Link className="btn" to="/simulador">Abrir en el simulador</Link>}
      </div>
      {simulated && <div style={{ marginBottom: 16 }}><Notice tone="warn">Nodo <strong>simulado</strong>: publica por el broker real, pero sus datos no son mediciones.</Notice></div>}
      <nav className="tabs" aria-label="Secciones de la ficha" style={{ marginBottom: 20 }}>
        {tab('ficha', 'Ficha técnica')}
        {!simulated && tab('conexion', 'Conexión y código')}
        {tab('validar', 'Validar mensajes')}
      </nav>
      {view === 'ficha' && (versions.isLoading ? <SkeletonBlock height={360} /> : versions.isError ? <ErrorState error={versions.error} /> : (
        <ProfileView nodeId={nodeId} versions={versions.data ?? []} retired={node.data?.status === 'retired'} />
      ))}
      {view === 'conexion' && <ConnectionKit nodeId={nodeId} platform={platform} />}
      {view === 'validar' && (kit.data ? <ContractChecker nodeId={nodeId} initial={JSON.stringify(kit.data.example_payload, null, 2)} /> : kit.isError ? <ErrorState error={kit.error} /> : <SkeletonBlock height={320} />)}
    </div>
  )
}

function Summary({ p }: { p: NodeProfile }) {
  const x = p.profile
  const rows: [string, string | undefined | null][] = [
    ['Plataforma', platformLabel(x.hardware.platform)],
    ['Placa', x.hardware.board],
    ['Microcontrolador', [x.hardware.mcu_model, x.hardware.mcu_revision && `rev. ${x.hardware.mcu_revision}`].filter(Boolean).join(' · ')],
    ['Firmware esperado', x.hardware.firmware_version],
    ['Sitio', [x.location?.site, x.location?.room].filter(Boolean).join(' · ')],
    ['Descripción', x.location?.description],
    ['Coordenadas', x.location?.latitude != null && x.location?.longitude != null ? `${x.location.latitude}, ${x.location.longitude}` : null],
    ['Conectividad', `${CONN_LABEL[x.connectivity.kind]}${x.connectivity.network_name ? ` · ${x.connectivity.network_name}` : ''}`],
    ['Calidad de red', QUALITY_LABEL[x.connectivity.network_quality ?? 'unknown']],
    ['Señal esperada', x.connectivity.expected_rssi_dbm != null ? `${x.connectivity.expected_rssi_dbm} dBm` : null],
    ['Alimentación', `${POWER_LABEL[x.power?.source ?? 'other']}${x.power?.battery_capacity_mah ? ` · ${x.power.battery_capacity_mah} mAh` : ''}${x.power?.has_backup ? ' · con respaldo' : ''}`],
    ['Periodo', x.sampling?.period_ms ? `${x.sampling.period_ms} ms` : null],
    ['Reloj esperado', x.sampling?.clock_source ? `${x.sampling.clock_source} · ${CLOCK_LABEL[x.sampling.clock_source]}` : null],
    ['Notas', x.notes],
  ]
  return (
    <dl className="kv">
      {rows.filter(([, v]) => v).map(([k, v]) => (
        <div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd className={['Microcontrolador', 'Firmware esperado', 'Periodo', 'Coordenadas', 'Señal esperada'].includes(k) ? 'm' : undefined}>{v}</dd></div>
      ))}
    </dl>
  )
}

function ProfileView({ nodeId, versions, retired }: { nodeId: string; versions: NodeProfile[]; retired: boolean }) {
  const canWrite = useCanWrite()
  const [editing, setEditing] = useState(false)
  const current = versions[0]
  if (!current && !editing) {
    return (
      <Empty title="Este nodo aún no tiene ficha" action={canWrite && !retired ? <button className="btn btn--primary" onClick={() => setEditing(true)}>Crear la ficha</button> : undefined}>
        Se registró antes del asistente de alta. La ficha guarda plataforma, microcontrolador, sensores, red, energía, periodo y reloj esperados.
      </Empty>
    )
  }
  if (editing) return <ProfileEditor nodeId={nodeId} current={current} onDone={() => setEditing(false)} />
  return (
    <div className="split">
      <section className="panel" aria-labelledby="pf-h">
        <div className="panel-head">
          <h2 id="pf-h">Versión {current!.version}</h2>
          {canWrite && !retired && current!.profile.hardware.platform !== 'simulated' && <button className="btn btn--sm" onClick={() => setEditing(true)}>Editar (nueva versión)</button>}
        </div>
        <div className="profile-grid panel-body">
          <PhotoImg nodeId={nodeId} photoId={current!.photo_id} platform={current!.profile.hardware.platform} alt={`Nodo ${nodeId}`} />
          <Summary p={current!} />
        </div>
        {(current!.profile.sensors ?? []).length > 0 && (
          <div className="tbl-wrap rule-top">
            <table className="tbl">
              <caption className="sr-only">Sensores</caption>
              <thead><tr><th>Sensor</th><th>Campo en data</th><th>Unidad</th></tr></thead>
              <tbody>
                {current!.profile.sensors!.map((s, i) => <tr key={i}><td>{s.model}</td><td className="m">{s.field ?? '—'}</td><td>{s.unit ?? '—'}</td></tr>)}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <aside className="panel" aria-labelledby="ver-h">
        <div className="panel-head"><h2 id="ver-h">Historial</h2><span className="chip chip--muted">{versions.length} versiones</span></div>
        <ol className="versions">
          {versions.map((v) => (
            <li key={v.version}>
              <div className="flex items-center gap-2 flex-wrap">
                <strong>v{v.version}</strong>
                <When iso={v.created_at} />
              </div>
              <p className="small">{v.change_note ?? 'Sin nota'} <span className="amber">· {v.created_by_email ?? `usuario ${v.created_by}`}</span></p>
              <p className="xs muted flex items-center gap-2">SHA-256 <span className="m">{v.profile_sha256.slice(0, 12)}…</span><CopyButton text={v.profile_sha256} /></p>
            </li>
          ))}
        </ol>
        <div className="panel-body rule-top"><p className="muted xs">Las versiones no se editan ni se borran. Cada una deja un evento NODE_PROFILE_VERSIONED con los campos que cambiaron.</p></div>
      </aside>
    </div>
  )
}

function ProfileEditor({ nodeId, current, onDone }: { nodeId: string; current?: NodeProfile; onDone: () => void }) {
  const qc = useQueryClient()
  const [form, setForm] = useState<ProfileForm>(() => (current ? fromProfile(current.profile) : emptyForm()))
  const set = (patch: Partial<ProfileForm>) => setForm((f) => ({ ...f, ...patch }))
  const [note, setNote] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [fileErr, setFileErr] = useState<string | null>(null)
  const [tried, setTried] = useState(false)
  const errors = formErrors(form)
  const m = useMutation({
    mutationFn: async () => {
      const photo = file ? await onboardingApi.uploadPhoto(nodeId, file) : null
      return onboardingApi.updateProfile(nodeId, {
        profile: toProfile(form), expected_version: current?.version ?? 0, photo_id: photo?.photo_id ?? null, keep_photo: true, change_note: note.trim() || null,
      })
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['profile-versions', nodeId] })
      void qc.invalidateQueries({ queryKey: ['kit', nodeId] })
      onDone()
    },
  })
  function onFile(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0] ?? null
    setFileErr(null)
    if (f && !PHOTO_TYPES.includes(f.type)) return setFileErr('Solo JPEG, PNG o WebP.')
    if (f && f.size > MAX_PHOTO) return setFileErr('La foto supera 2 MiB.')
    setFile(f)
  }
  const stale = m.error instanceof ApiError && m.error.status === 409
  return (
    <form className="panel panel-body stack" noValidate onSubmit={(e) => { e.preventDefault(); setTried(true); if (!Object.keys(errors).length && !fileErr) m.mutate() }}>
      <h2 className="h-small">Nueva versión de la ficha{current ? ` (sobre la v${current.version})` : ''}</h2>
      {!current && (
        <div className="field">
          <label htmlFor="pl">Plataforma</label>
          <select id="pl" className="select" value={form.platform} onChange={(e) => set({ platform: e.target.value as ProfileForm['platform'] })}>
            <option value="">Elige una</option>
            {['esp32', 'esp8266', 'raspberry-pi', 'arduino', 'stm32', 'rp2040', 'other'].map((p) => <option key={p} value={p}>{platformLabel(p)}</option>)}
          </select>
          {tried && errors.platform && <span className="err">{errors.platform}</span>}
        </div>
      )}
      <HardwareFields form={form} set={set} errors={{}} />
      <SensorFields form={form} set={set} errors={tried ? errors : {}} />
      <PlaceFields form={form} set={set} errors={tried ? errors : {}} />
      <SamplingFields form={form} set={set} errors={tried ? errors : {}} />
      <div className="form-grid">
        <div className="field">
          <label htmlFor="photo2">Foto nueva <span className="muted">(opcional)</span></label>
          <input id="photo2" type="file" className="file" accept={PHOTO_TYPES.join(',')} onChange={onFile} />
          <span className={fileErr ? 'err' : 'hint'}>{fileErr ?? 'Si no subes otra, se conserva la actual.'}</span>
        </div>
        <div className="field">
          <label htmlFor="note">Qué cambió y por qué</label>
          <input id="note" className="input" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="Cambio de router: la red pasa a estable" />
          <span className="hint">Queda en el historial y en la auditoría.</span>
        </div>
      </div>
      {stale && <Notice tone="bad">{(m.error as ApiError).problem.detail}</Notice>}
      {m.isError && !stale && <ErrorState error={m.error} />}
      <div className="flex gap-3 flex-wrap">
        <button className="btn btn--primary" type="submit" disabled={m.isPending}>{m.isPending ? 'Guardando…' : 'Guardar como versión nueva'}</button>
        <button className="btn btn--quiet" type="button" onClick={onDone}>Cancelar</button>
      </div>
    </form>
  )
}
