// Una función por operación de la API real (backend/openapi.json). Es la única capa que conoce
// rutas y parámetros; los tipos de consulta salen del OpenAPI, así que un parámetro que la API
// no acepta (o que cambia de nombre) rompe `npm run typecheck`, no la pantalla en producción.
import { getJson, request, sendJson } from './client'
import type {
  AuditEventPage, DeviceType, DeviceTypeCreate, Field, GetQuery, IntegrityReport, Node, NodeCreate,
  NodeCreated, ObservationDetail, ObservationPage, RawMessageDetail, RawMessagePage, Series, Session, User,
} from './types'

const enc = encodeURIComponent

type NodesQ = GetQuery<'/api/v1/tenants/{tenant_id}/nodes'>
type SeriesQ = GetQuery<'/api/v1/nodes/{node_id}/series'>
type ObservationsQ = GetQuery<'/api/v1/nodes/{node_id}/observations'>
type IntegrityQ = GetQuery<'/api/v1/nodes/{node_id}/integrity'>
type AuditQ = GetQuery<'/api/v1/audit-events'>
type RawQ = GetQuery<'/api/v1/raw-messages'>
type ExportQ = GetQuery<'/api/v1/nodes/{node_id}/export'>

export const api = {
  login: (email: string, password: string) => sendJson<Session>('POST', '/auth/login', { email, password }),
  logout: (refresh_token?: string | null) => sendJson<void>('POST', '/auth/logout', refresh_token ? { refresh_token } : {}),
  me: () => getJson<User>('/auth/me'),

  deviceTypes: () => getJson<DeviceType[]>('/device-types'),
  createDeviceType: (body: DeviceTypeCreate) => sendJson<DeviceType>('POST', '/device-types', body),

  nodes: (tenant: string, status: NonNullable<NodesQ['status']> = 'all') =>
    getJson<Node[]>(`/tenants/${enc(tenant)}/nodes`, { status } satisfies NodesQ),
  node: (nodeId: string) => getJson<Node>(`/nodes/${enc(nodeId)}`),
  createNode: (tenant: string, body: NodeCreate) => sendJson<NodeCreated>('POST', `/tenants/${enc(tenant)}/nodes`, body),
  retireNode: (nodeId: string, reason: string) => sendJson<Node>('POST', `/nodes/${enc(nodeId)}/retire`, { reason }),

  fields: (nodeId: string) => getJson<Field[]>(`/nodes/${enc(nodeId)}/fields`),
  series: (nodeId: string, q: SeriesQ, signal?: AbortSignal) =>
    getJson<Series>(`/nodes/${enc(nodeId)}/series`, q, signal),
  observations: (nodeId: string, q: ObservationsQ) =>
    getJson<ObservationPage>(`/nodes/${enc(nodeId)}/observations`, q),
  observation: (id: number) => getJson<ObservationDetail>(`/observations/${id}`),
  integrity: (nodeId: string, q: IntegrityQ = {}) =>
    getJson<IntegrityReport>(`/nodes/${enc(nodeId)}/integrity`, q),
  auditEvents: (q: AuditQ) => getJson<AuditEventPage>('/audit-events', q),
  rawMessages: (q: RawQ) => getJson<RawMessagePage>('/raw-messages', q),
  rawMessage: (id: number) => getJson<RawMessageDetail>(`/raw-messages/${id}`),

  /** Devuelve el cuerpo exacto y las cabeceras de procedencia, para verificarlo antes de guardarlo. */
  exportNode: async (nodeId: string, q: ExportQ) => {
    // Sin metadatos embebidos: el cuerpo es solo datos y su SHA-256 viaja en X-Export-Sha256.
    const query: ExportQ = { embed_metadata: false, ...q }
    const res = await request('GET', `/nodes/${enc(nodeId)}/export`, { query })
    const bytes = new Uint8Array(await res.arrayBuffer())
    return {
      bytes,
      contentType: res.headers.get('Content-Type') ?? 'application/octet-stream',
      exportId: res.headers.get('X-Export-Id'),
      sha256: res.headers.get('X-Export-Sha256'),
      query: res.headers.get('X-Export-Query'),
      generatedAt: res.headers.get('X-Export-Generated-At'),
      rows: res.headers.get('X-Export-Rows'),
    }
  },
}
