// Análisis libre: explorador de consultas, Y frente a X, marcas, agregados, flujo en vivo y
// gráficas/tableros guardados. Igual que endpoints.ts, es la única capa que conoce estas rutas.
import { getJson, getTokens, buildUrl, request, sendJson } from './client'
import type { components, paths } from './schema'
import type { GetQuery } from './types'

type S = components['schemas']
export type QueryRequest = S['QueryRequest']
export type QueryPage = S['QueryPage']
export type QueryRow = S['QueryRow']
export type Condition = S['Condition']
export type ConditionOp = S['ConditionOp']
export type XYSeries = S['XYSeries']
export type MarkList = S['MarkList']
export type Mark = S['Mark']
export type AggregateResponse = S['AggregateResponse']
export type Chart = S['Chart']
export type ChartIn = S['ChartIn']
export type ChartSpec = S['ChartSpec']
export type SeriesRef = S['SeriesRef']
export type Dashboard = S['Dashboard']
export type DashboardIn = S['DashboardIn']
export type DashboardItem = S['DashboardItem']

const enc = encodeURIComponent
type XYQ = GetQuery<'/api/v1/nodes/{node_id}/xy'>
type MarksQ = GetQuery<'/api/v1/nodes/{node_id}/marks'>
type AggQ = GetQuery<'/api/v1/nodes/{node_id}/aggregates'>
type QueryQ = NonNullable<paths['/api/v1/query/observations']['post']['parameters']['query']>
type ExportQ = NonNullable<paths['/api/v1/query/export']['post']['parameters']['query']>

async function postJson<T>(path: string, body: unknown, query?: Record<string, string | number | boolean | null | undefined>, signal?: AbortSignal): Promise<T> {
  const res = await request('POST', path, { body, query, signal })
  return (await res.json()) as T
}

export const analysis = {
  query: (body: QueryRequest, q: QueryQ = {}, signal?: AbortSignal) => postJson<QueryPage>('/query/observations', body, q, signal),
  exportQuery: async (body: QueryRequest, q: ExportQ) => {
    const res = await request('POST', '/query/export', { body, query: q })
    const bytes = new Uint8Array(await res.arrayBuffer())
    return {
      bytes,
      contentType: res.headers.get('Content-Type') ?? 'application/octet-stream',
      exportId: res.headers.get('X-Export-Id'),
      sha256: res.headers.get('X-Export-Sha256'),
      querySha256: res.headers.get('X-Export-Query-Sha256'),
      generatedAt: res.headers.get('X-Export-Generated-At'),
      rows: res.headers.get('X-Export-Rows'),
    }
  },
  xy: (nodeId: string, q: XYQ, signal?: AbortSignal) => getJson<XYSeries>(`/nodes/${enc(nodeId)}/xy`, q, signal),
  marks: (nodeId: string, q: MarksQ, signal?: AbortSignal) => getJson<MarkList>(`/nodes/${enc(nodeId)}/marks`, q, signal),
  aggregates: (nodeId: string, q: AggQ, signal?: AbortSignal) => getJson<AggregateResponse>(`/nodes/${enc(nodeId)}/aggregates`, q, signal),

  charts: (tenant: string) => getJson<Chart[]>(`/tenants/${enc(tenant)}/charts`),
  chart: (id: string) => getJson<Chart>(`/charts/${enc(id)}`),
  createChart: (tenant: string, body: ChartIn) => sendJson<Chart>('POST', `/tenants/${enc(tenant)}/charts`, body),
  updateChart: async (id: string, body: ChartIn & { revision: number }) => (await (await request('PUT', `/charts/${enc(id)}`, { body })).json()) as Chart,
  archiveChart: (id: string, revision: number) => sendJson<void>('POST', `/charts/${enc(id)}/archive`, { revision }),

  dashboards: (tenant: string) => getJson<Dashboard[]>(`/tenants/${enc(tenant)}/dashboards`),
  dashboard: (id: string) => getJson<Dashboard>(`/dashboards/${enc(id)}`),
  createDashboard: (tenant: string, body: DashboardIn) => sendJson<Dashboard>('POST', `/tenants/${enc(tenant)}/dashboards`, body),
  updateDashboard: async (id: string, body: DashboardIn & { revision: number }) => (await (await request('PUT', `/dashboards/${enc(id)}`, { body })).json()) as Dashboard,
  archiveDashboard: (id: string, revision: number) => sendJson<void>('POST', `/dashboards/${enc(id)}/archive`, { revision }),
}

// ---------------------------------------------------------------- flujo en vivo (SSE)

export type LiveObservation = {
  observation_id: number
  node_id: string
  boot_counter: number
  sample_sequence: number
  server_received_at: string
  t_server_ms: number
  device_utc: string | null
  t_device_ms: number | null
  time_quality: string
  delivery_type: string
  classification: string | null
  prev_sequence: number | null
  first_raw_message_id: number
  observation_sha256: string
  values: Record<string, number | null>
}
export type LiveReception = {
  raw_message_id: number
  node_id: string
  server_received_at: string
  t_server_ms: number
  validation_status: string
  rejection_code: string | null
  classification: string | null
  boot_counter: number | null
  sample_sequence: number | null
  observation_id: number | null
  payload_sha256: string
}
export type LiveEvent =
  | { type: 'hello'; data: { node_id: string; since: string; poll_seconds: number } }
  | { type: 'observation'; data: LiveObservation }
  | { type: 'reception'; data: LiveReception }
  | { type: 'end'; data: { reason: string; resume_since: string } }

/** Separa un texto SSE en eventos completos; devuelve los eventos y el resto sin terminar. */
export function parseSse(buffer: string): { events: LiveEvent[]; rest: string } {
  const events: LiveEvent[] = []
  const blocks = buffer.split('\n\n')
  const rest = blocks.pop() ?? ''
  for (const block of blocks) {
    let type = ''
    let data = ''
    for (const line of block.split('\n')) {
      if (line.startsWith('event: ')) type = line.slice(7)
      else if (line.startsWith('data: ')) data += line.slice(6)
    }
    if (!type || !data) continue
    try {
      events.push({ type, data: JSON.parse(data) } as LiveEvent)
    } catch {
      /* bloque corrupto: se ignora, el siguiente sondeo no depende de él */
    }
  }
  return { events, rest }
}

/**
 * Abre el flujo en vivo de un nodo con fetch (EventSource no admite la cabecera Authorization).
 * Reconecta sola con `since` = último instante visto; el cliente descarta ids repetidos.
 */
export function openLive(
  nodeId: string,
  fields: string[],
  onEvent: (e: LiveEvent) => void,
  onState: (s: 'conectando' | 'en vivo' | 'reconectando' | 'cerrado', err?: string) => void,
  since?: string,
): () => void {
  const ctrl = new AbortController()
  let resume = since
  let stopped = false
  const run = async () => {
    let attempt = 0
    while (!stopped) {
      onState(attempt ? 'reconectando' : 'conectando')
      try {
        const url = buildUrl(`/nodes/${enc(nodeId)}/live`, { fields, since: resume, max_seconds: 900 })
        const token = getTokens()?.access
        const res = await fetch(url, { headers: { Accept: 'text/event-stream', ...(token ? { Authorization: `Bearer ${token}` } : {}) }, signal: ctrl.signal })
        if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`)
        onState('en vivo')
        attempt = 0
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
        let buf = ''
        for (;;) {
          const { value, done } = await reader.read()
          if (done) break
          const out = parseSse(buf + value)
          buf = out.rest
          for (const e of out.events) {
            if (e.type === 'observation') resume = e.data.server_received_at
            if (e.type === 'end') resume = e.data.resume_since
            onEvent(e)
          }
        }
      } catch (err) {
        if (stopped) break
        onState('reconectando', (err as Error).message)
      }
      attempt++
      await new Promise((r) => setTimeout(r, Math.min(15_000, 1000 * 2 ** Math.min(attempt, 4))))
    }
    onState('cerrado')
  }
  void run()
  return () => {
    stopped = true
    ctrl.abort()
  }
}
