// Secciones del formulario de la ficha del nodo. Las usa el asistente (un paso por sección)
// y la edición de la ficha (todas juntas).
import type { ReactNode } from 'react'
import { CLOCK_LABEL, CONN_LABEL, POWER_LABEL, QUALITY_LABEL, type ProfileForm } from '../lib/profileForm'

type Props = {
  form: ProfileForm
  set: (patch: Partial<ProfileForm>) => void
  errors: Record<string, string>
  fieldSuggestions?: { name: string; unit?: string }[]
}

function Field({ id, label, hint, error, children, wide }: { id: string; label: string; hint?: ReactNode; error?: string; children: ReactNode; wide?: boolean }) {
  return (
    <div className={`field${wide ? ' span-2' : ''}`}>
      <label htmlFor={id}>{label}</label>
      {children}
      {error ? <span className="err">{error}</span> : hint ? <span className="hint">{hint}</span> : null}
    </div>
  )
}

function Seg<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: Record<string, string>; onChange: (v: T) => void }) {
  return (
    <div className="field span-2">
      <span className="label-like">{label}</span>
      <div className="seg seg--wrap" role="group" aria-label={label}>
        {Object.entries(options).map(([k, v]) => (
          <button type="button" key={k} aria-pressed={value === k} onClick={() => onChange(k as T)}>{v}</button>
        ))}
      </div>
    </div>
  )
}

export function HardwareFields({ form, set, errors }: Props) {
  return (
    <div className="form-grid">
      <Field id="board" label="Placa" hint="Modelo comercial de la placa.">
        <input id="board" className="input" value={form.board} onChange={(e) => set({ board: e.target.value })} maxLength={80} />
      </Field>
      <Field id="mcu_model" label="Microcontrolador o módulo" hint="El chip exacto, p. ej. ESP32-WROOM-32E.">
        <input id="mcu_model" className="input m" value={form.mcu_model} onChange={(e) => set({ mcu_model: e.target.value })} maxLength={80} />
      </Field>
      <Field id="mcu_revision" label="Revisión" hint="Del silicio o de la placa, si la conoces.">
        <input id="mcu_revision" className="input m" value={form.mcu_revision} onChange={(e) => set({ mcu_revision: e.target.value })} maxLength={40} placeholder="v3.0" />
      </Field>
      <Field id="firmware_version" label="Versión de firmware esperada" hint={<>Se compara con <span className="m">node.firmware</span> de cada mensaje.</>}>
        <input id="firmware_version" className="input m" value={form.firmware_version} onChange={(e) => set({ firmware_version: e.target.value })} maxLength={80} />
      </Field>
      {errors.hardware && <span className="err span-2">{errors.hardware}</span>}
    </div>
  )
}

export function SensorFields({ form, set, errors, fieldSuggestions = [] }: Props) {
  const rows = form.sensors
  const update = (i: number, patch: Partial<ProfileForm['sensors'][number]>) => set({ sensors: rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  return (
    <div className="stack-sm">
      <p className="muted small">Qué sensores lleva y qué campo de <span className="m">data</span> produce cada uno. La unidad va también en el nombre del campo (p. ej. <span className="m">temperature_c</span>).</p>
      {rows.length === 0 && <p className="small">Sin sensores declarados.</p>}
      {rows.map((r, i) => (
        <div className="sensor-row" key={i}>
          <div className="field">
            <label htmlFor={`s-model-${i}`}>Modelo</label>
            <input id={`s-model-${i}`} className="input" value={r.model} onChange={(e) => update(i, { model: e.target.value })} placeholder="SHT31" maxLength={80} aria-invalid={!!errors[`sensor.${i}`]} />
          </div>
          <div className="field">
            <label htmlFor={`s-field-${i}`}>Campo en data</label>
            <input id={`s-field-${i}`} className="input m" list="data-fields" value={r.field} onChange={(e) => update(i, { field: e.target.value })} placeholder="temperature_c" />
          </div>
          <div className="field">
            <label htmlFor={`s-unit-${i}`}>Unidad</label>
            <input id={`s-unit-${i}`} className="input" value={r.unit} onChange={(e) => update(i, { unit: e.target.value })} placeholder="°C" maxLength={40} />
          </div>
          <button type="button" className="btn btn--quiet btn--sm" onClick={() => set({ sensors: rows.filter((_, j) => j !== i) })} aria-label={`Quitar sensor ${i + 1}`}>Quitar</button>
          {errors[`sensor.${i}`] && <span className="err sensor-err">{errors[`sensor.${i}`]}</span>}
        </div>
      ))}
      <datalist id="data-fields">
        {fieldSuggestions.map((f) => <option key={f.name} value={f.name} />)}
      </datalist>
      <div className="flex gap-2 flex-wrap">
        <button type="button" className="btn btn--sm" onClick={() => set({ sensors: [...rows, { model: '', field: '', unit: '' }] })}>Añadir sensor</button>
        {fieldSuggestions.length > 0 && rows.length === 0 && (
          <button type="button" className="btn btn--quiet btn--sm" onClick={() => set({ sensors: fieldSuggestions.map((f) => ({ model: '', field: f.name, unit: f.unit ?? '' })) })}>
            Una fila por campo del tipo ({fieldSuggestions.length})
          </button>
        )}
      </div>
    </div>
  )
}

export function PlaceFields({ form, set, errors }: Props) {
  return (
    <div className="stack">
      <div className="form-grid">
        <Field id="site" label="Sitio"><input id="site" className="input" value={form.site} onChange={(e) => set({ site: e.target.value })} placeholder="Laboratorio A" maxLength={80} /></Field>
        <Field id="room" label="Sala o punto"><input id="room" className="input" value={form.room} onChange={(e) => set({ room: e.target.value })} placeholder="Sala limpia, rack 2" maxLength={80} /></Field>
        <Field id="description" label="Descripción" wide><input id="description" className="input" value={form.description} onChange={(e) => set({ description: e.target.value })} maxLength={200} placeholder="A 1,5 m del suelo, lejos de la ventana" /></Field>
        <Field id="latitude" label="Latitud" error={errors.latitude}><input id="latitude" className="input m" inputMode="decimal" value={form.latitude} onChange={(e) => set({ latitude: e.target.value })} placeholder="-23.6509" aria-invalid={!!errors.latitude} /></Field>
        <Field id="longitude" label="Longitud" error={errors.longitude}><input id="longitude" className="input m" inputMode="decimal" value={form.longitude} onChange={(e) => set({ longitude: e.target.value })} placeholder="-70.3975" aria-invalid={!!errors.longitude} /></Field>
      </div>
      <div className="form-grid">
        <Seg label="Conectividad" value={form.conn_kind} options={CONN_LABEL} onChange={(v) => set({ conn_kind: v })} />
        <Seg label="Calidad de la red esperada" value={form.network_quality} options={QUALITY_LABEL} onChange={(v) => set({ network_quality: v })} />
        <Field id="network_name" label={form.conn_kind === 'cellular' ? 'APN' : 'Nombre de la red (SSID)'} hint="Sin contraseña: la plataforma no guarda secretos de red.">
          <input id="network_name" className="input" value={form.network_name} onChange={(e) => set({ network_name: e.target.value })} maxLength={80} autoComplete="off" />
        </Field>
        <Field id="rssi" label="Señal esperada (dBm)" error={errors.rssi} hint="Opcional, p. ej. -67.">
          <input id="rssi" className="input m" inputMode="numeric" value={form.rssi} onChange={(e) => set({ rssi: e.target.value })} aria-invalid={!!errors.rssi} />
        </Field>
      </div>
      <div className="form-grid">
        <Seg label="Alimentación" value={form.power_source} options={POWER_LABEL} onChange={(v) => set({ power_source: v })} />
        {(form.power_source === 'battery' || form.power_source === 'solar') && (
          <Field id="battery_mah" label="Capacidad de la batería (mAh)" error={errors.battery_mah}>
            <input id="battery_mah" className="input m" inputMode="numeric" value={form.battery_mah} onChange={(e) => set({ battery_mah: e.target.value })} aria-invalid={!!errors.battery_mah} />
          </Field>
        )}
        <label className="check span-2">
          <input type="checkbox" checked={form.has_backup} onChange={(e) => set({ has_backup: e.target.checked })} />
          <span>Tiene respaldo de energía (SAI o batería de respaldo)</span>
        </label>
      </div>
    </div>
  )
}

export function SamplingFields({ form, set, errors }: Props) {
  return (
    <div className="form-grid">
      <Field id="period_s" label="Periodo de muestreo (s)" error={errors.period_s} hint={<>Se compara con <span className="m">sampling.period_ms</span> y define cuándo un nodo está atrasado.</>}>
        <input id="period_s" className="input m" inputMode="decimal" value={form.period_s} onChange={(e) => set({ period_s: e.target.value })} aria-invalid={!!errors.period_s} />
      </Field>
      <Field id="clock_source" label="Fuente de reloj esperada" hint={<>Lo que declarará en <span className="m">time.source</span>.</>}>
        <select id="clock_source" className="select" value={form.clock_source} onChange={(e) => set({ clock_source: e.target.value as ProfileForm['clock_source'] })}>
          {Object.entries(CLOCK_LABEL).map(([k, v]) => <option key={k} value={k}>{k} · {v}</option>)}
        </select>
      </Field>
      <Field id="notes" label="Notas" wide>
        <textarea id="notes" className="textarea textarea--short" value={form.notes} onChange={(e) => set({ notes: e.target.value })} maxLength={2000} placeholder="Calibración, mantenimiento, lo que deba saber quien lea los datos." />
      </Field>
    </div>
  )
}
