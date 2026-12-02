import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../../api/endpoints'
import type { Node, TimeBasis } from '../../api/types'
import { CopyButton } from '../../components/Bits'
import { Icon } from '../../components/Icon'
import { ErrorState, Notice } from '../../components/States'
import { sha256Hex } from '../../lib/bytes'
import { bytes as fmtBytes, int, utc } from '../../lib/format'

const ranges = [
  { v: 1, label: '1 h' },
  { v: 6, label: '6 h' },
  { v: 24, label: '24 h' },
  { v: 48, label: '48 h' },
]

function save(data: BlobPart, name: string, type: string) {
  const url = URL.createObjectURL(new Blob([data], { type }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

export function ExportTab({ node }: { node: Node }) {
  const [format, setFormat] = useState<'csv' | 'ndjson'>('csv')
  const [hours, setHours] = useState(24)
  const [basis, setBasis] = useState<TimeBasis>('server')
  const [raw, setRaw] = useState(false)
  const [dups, setDups] = useState(false)

  const m = useMutation({
    mutationFn: async () => {
      const to = new Date()
      const from = new Date(to.getTime() - hours * 3_600_000)
      const res = await api.exportNode(node.node_id, { format, from: from.toISOString(), to: to.toISOString(), time_basis: basis, include_raw: format === 'ndjson' && raw, include_duplicates: dups })
      const computed = await sha256Hex(res.bytes)
      const text = new TextDecoder().decode(res.bytes)
      const lines = text.split('\n').filter(Boolean)
      return { ...res, computed, rows: format === 'csv' ? Math.max(0, lines.length - 1) : lines.length, preview: lines.slice(0, 6), from, to }
    },
  })
  const r = m.data
  const name = r ? `${node.node_id}_${r.from.toISOString().slice(0, 16).replace(/[:T]/g, '')}_${r.to.toISOString().slice(0, 16).replace(/[:T]/g, '')}.${format}` : ''
  const ok = r ? r.sha256 === r.computed : null

  return (
    <div className="split">
      <form className="panel" onSubmit={(e) => { e.preventDefault(); m.mutate() }}>
        <div className="panel-head"><h2>Qué exportar</h2></div>
        <div className="panel-body stack">
          <div className="form-grid">
            <div className="field">
              <span className="label" id="fmt-l">Formato</span>
              <div className="seg" role="group" aria-labelledby="fmt-l">
                <button type="button" aria-pressed={format === 'csv'} onClick={() => setFormat('csv')}>CSV</button>
                <button type="button" aria-pressed={format === 'ndjson'} onClick={() => setFormat('ndjson')}>NDJSON</button>
              </div>
              <span className="hint">{format === 'csv' ? 'Una fila por observación, data aplanado en columnas.' : 'Un objeto por línea, data íntegro.'}</span>
            </div>
            <div className="field">
              <span className="label" id="win-l">Ventana hasta ahora</span>
              <div className="seg" role="group" aria-labelledby="win-l">
                {ranges.map((x) => <button key={x.v} type="button" aria-pressed={hours === x.v} onClick={() => setHours(x.v)}>{x.label}</button>)}
              </div>
            </div>
            <div className="field span-2">
              <span className="label" id="basis-l">Filtrar y ordenar por</span>
              <div className="seg" role="group" aria-labelledby="basis-l">
                <button type="button" aria-pressed={basis === 'server'} onClick={() => setBasis('server')}>Recepción en el servidor</button>
                <button type="button" aria-pressed={basis === 'device'} onClick={() => setBasis('device')}>Reloj del dispositivo</button>
              </div>
              <span className="hint">Los tres relojes van siempre en el archivo; esto solo decide la ventana y el orden.</span>
            </div>
          </div>
          <label className="check">
            <input type="checkbox" checked={format === 'ndjson' && raw} disabled={format !== 'ndjson'} onChange={(e) => setRaw(e.target.checked)} />
            <span>Incluir el payload crudo de cada observación<br /><span className="muted small">Bytes exactos en base64 con su SHA-256. Solo en NDJSON.</span></span>
          </label>
          <label className="check">
            <input type="checkbox" checked={dups} onChange={(e) => setDups(e.target.checked)} />
            <span>Incluir duplicados y conflictos<br /><span className="muted small">Por defecto solo va la observación canónica de cada identidad.</span></span>
          </label>
          <div><button className="btn btn--primary" type="submit" disabled={m.isPending}>{m.isPending ? 'Generando y verificando…' : 'Generar y verificar'}</button></div>
          {m.isError && <ErrorState error={m.error} retry={() => m.mutate()} />}
        </div>
      </form>

      <aside className="panel" aria-live="polite">
        <div className="panel-head"><h2>Archivo</h2></div>
        {!r ? (
          <div className="panel-body"><p className="muted">El archivo se descarga aquí primero, se calcula su SHA-256 en este navegador y se compara con la huella que firmó la API antes de guardarlo.</p></div>
        ) : (
          <div className="panel-body stack">
            {ok ? (
              <Notice tone="ok">Verificado: el SHA-256 calculado aquí coincide con el que envió la API.</Notice>
            ) : (
              <Notice tone="bad">{r.sha256 ? 'El SHA-256 no coincide con el de la API. No uses este archivo; vuelve a generarlo.' : 'La API no envió X-Export-Sha256, así que no se puede verificar.'}</Notice>
            )}
            <dl className="kv">
              <dt>Nombre</dt><dd className="m">{name}</dd>
              <dt>Filas</dt><dd className="m">{int(r.rows)}</dd>
              <dt>Tamaño</dt><dd className="m">{fmtBytes(r.bytes.length)}</dd>
              <dt>SHA-256</dt><dd className="m" style={{ wordBreak: 'break-all' }}>{r.computed}</dd>
              <dt>Consulta</dt><dd className="m muted" style={{ wordBreak: 'break-all' }}>{r.query ?? '—'}</dd>
              <dt>Generado</dt><dd className="m cool">{utc(r.generatedAt)}</dd>
            </dl>
            <div className="flex flex-wrap gap-2">
              <button className="btn btn--primary" type="button" disabled={!ok} onClick={() => save(r.bytes as BlobPart, name, r.contentType)}><Icon name="download" />Guardar archivo</button>
              <button className="btn" type="button" onClick={() => save(JSON.stringify({ file: name, sha256: r.computed, api_sha256: r.sha256, rows: r.rows, bytes: r.bytes.length, query: r.query, generated_at: r.generatedAt, verified_in_browser: ok }, null, 2), `${name}.manifest.json`, 'application/json')}>Guardar manifiesto</button>
              <CopyButton text={r.computed} label="Copiar SHA-256" />
            </div>
            <div className="panel" style={{ overflow: 'hidden' }}>
              <div className="panel-head"><h3>Primeras líneas</h3></div>
              <pre className="code nowrap" style={{ maxHeight: 220 }}>{r.preview.join('\n')}</pre>
            </div>
          </div>
        )}
      </aside>
    </div>
  )
}
