import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { api } from '../api/endpoints'
import { useCanWrite } from '../auth/AuthProvider'
import { ErrorState, Notice } from '../components/States'
import { sha256Hex } from '../lib/bytes'

const SLUG = /^[a-z0-9][a-z0-9-]{2,63}$/
const TEMPLATE = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "required": ["temperature_c"],
  "properties": {
    "temperature_c": { "type": ["number", "null"] }
  }
}`

function parseSchema(text: string): { value?: Record<string, unknown>; error?: string } {
  try {
    const v = JSON.parse(text) as unknown
    if (!v || typeof v !== 'object' || Array.isArray(v)) return { error: 'El esquema debe ser un objeto JSON.' }
    if ((v as Record<string, unknown>).type !== 'object') return { error: 'El esquema de data debe declarar "type": "object".' }
    return { value: v as Record<string, unknown> }
  } catch (e) {
    const msg = e instanceof Error ? e.message : 'JSON no válido'
    const pos = /position (\d+)/.exec(msg)
    if (pos) {
      const before = text.slice(0, Number(pos[1]))
      const line = before.split('\n').length
      const col = before.length - before.lastIndexOf('\n')
      return { error: `JSON no válido en la línea ${line}, columna ${col}.` }
    }
    return { error: `JSON no válido: ${msg}` }
  }
}

export function DeviceTypeNewPage() {
  const canWrite = useCanWrite()
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const types = useQuery({ queryKey: ['device-types'], queryFn: api.deviceTypes })
  const from = sp.get('de') ?? ''
  const [id, setId] = useState(from)
  const [description, setDescription] = useState('')
  const [schema, setSchema] = useState(TEMPLATE)
  const [touched, setTouched] = useState(false)
  const [localSha, setLocalSha] = useState('')
  const latest = useMemo(() => Math.max(0, ...(types.data ?? []).filter((t) => t.device_type_id === id).map((t) => t.version)), [types.data, id])
  const version = latest + 1
  const parsed = useMemo(() => parseSchema(schema), [schema])

  useEffect(() => {
    if (!from || !types.data) return
    const prev = types.data.filter((t) => t.device_type_id === from).sort((a, z) => z.version - a.version)[0]
    if (prev) {
      setSchema(JSON.stringify(prev.data_schema, null, 2))
      setDescription(prev.description ?? '')
    }
  }, [from, types.data])
  useEffect(() => {
    void sha256Hex(new TextEncoder().encode(schema)).then(setLocalSha)
  }, [schema])

  const m = useMutation({
    mutationFn: () => api.createDeviceType({ device_type_id: id, version, description: description || undefined, data_schema: parsed.value! }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['device-types'] })
      nav('/tipos')
    },
  })
  const serverErr = m.error instanceof ApiError ? m.error.fieldErrors() : {}
  const idErr = touched && !SLUG.test(id) ? 'De 3 a 64 caracteres: minúsculas, dígitos y guiones.' : serverErr.device_type_id
  const schemaErr = parsed.error ?? serverErr.data_schema

  function submit(e: FormEvent) {
    e.preventDefault()
    setTouched(true)
    if (!SLUG.test(id) || parsed.error) return
    m.mutate()
  }

  if (!canWrite) {
    return <div className="page"><h1>Publicar tipo</h1><div style={{ marginTop: 16 }}><Notice tone="warn">Tu rol es de lectura; no puedes publicar tipos de dispositivo.</Notice></div></div>
  }

  return (
    <div className="page">
      <p><Link className="link small" to="/tipos">Tipos de dispositivo</Link></p>
      <div className="page-head" style={{ marginTop: 8 }}>
        <div>
          <h1>{from ? <>Nueva versión de <span className="mono-id">{from}</span></> : 'Publicar tipo de dispositivo'}</h1>
          <p>Al publicar, el esquema queda fijo. Los nodos de versiones anteriores siguen validándose con la suya.</p>
        </div>
      </div>
      <form className="panel panel-body" onSubmit={submit} noValidate>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="dt-id">Identificador</label>
            <input id="dt-id" className="input m" value={id} onChange={(e) => setId(e.target.value.toLowerCase())} readOnly={!!from} placeholder="generic-env" aria-invalid={!!idErr} spellCheck={false} />
            {idErr ? <span className="err">{idErr}</span> : <span className="hint">Es el device_type.id del mensaje.</span>}
          </div>
          <div className="field">
            <label htmlFor="dt-v">Versión</label>
            <input id="dt-v" className="input m" value={version} readOnly aria-describedby="dt-v-h" />
            <span id="dt-v-h" className={serverErr.version ? 'err' : 'hint'}>{serverErr.version ?? (latest ? `La publicada más reciente es la ${latest}.` : 'Primera versión de este identificador.')}</span>
          </div>
          <div className="field span-2">
            <label htmlFor="dt-desc">Descripción</label>
            <input id="dt-desc" className="input" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Qué mide y con qué sensores" />
          </div>
          <div className="field span-2">
            <label htmlFor="dt-schema">JSON Schema de data (draft 2020-12)</label>
            <textarea id="dt-schema" className="textarea" rows={16} value={schema} onChange={(e) => setSchema(e.target.value)} aria-invalid={!!schemaErr} spellCheck={false} />
            {schemaErr ? <span className="err">{schemaErr}</span> : <span className="hint">SHA-256 de este texto: <span className="m">{localSha.slice(0, 16)}</span>. La huella definitiva la calcula el servidor al publicar.</span>}
          </div>
        </div>
        {m.isError && m.error instanceof ApiError && m.error.problem.detail && <div style={{ marginTop: 16 }}><Notice tone="bad">{m.error.problem.detail}</Notice></div>}
        {m.isError && !(m.error instanceof ApiError) && <div style={{ marginTop: 16 }}><ErrorState error={m.error} /></div>}
        <div className="flex gap-3" style={{ marginTop: 20 }}>
          <button className="btn btn--primary" type="submit" disabled={m.isPending || types.isLoading}>{m.isPending ? 'Publicando…' : `Publicar versión ${version}`}</button>
          <Link className="btn btn--quiet" to="/tipos">Cancelar</Link>
        </div>
      </form>
    </div>
  )
}
