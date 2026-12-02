// Una función por operación del contrato. Es la única capa que conoce rutas y parámetros.
import { getJson, request, sendJson } from './client'
import type {
  AuditEventPage, DeviceType, DeviceTypeCreate, Field, IntegrityReport, Node, NodeCreate,
  NodeCreated, ObservationDetail, ObservationPage, RawMessageDetail, RawMessagePage, Series, Session, Severity,
  TimeBasis, User,
} from './types'

const enc = encodeURIComponent

export const api = {
  login: (email: string, password: string) => sendJson<Session & { refresh_token?: string }>('POST', '/auth/login', { email, password }),
  logout: (refresh_token?: string | null) => sendJson<void>('POST', '/auth/logout', refresh_token ? { refresh_token } : {}),
  me: () => getJson<User>('/auth/me'),

  deviceTypes: () => getJson<DeviceType[]>('/device-types'),
  createDeviceType: (body: DeviceTypeCreate) => sendJson<DeviceType>('POST', '/device-types', body),

  nodes: (tenant: string, status: 'active' | 'retired' | 'all' = 'all') =>
    getJson<Node[]>(`/tenants/${enc(tenant)}/nodes`, { status }),
  node: (nodeId: string) => getJson<Node>(`/nodes/${enc(nodeId)}`),
  createNode: (tenant: string, body: NodeCreate) => sendJson<NodeCreated>('POST', `/tenants/${enc(tenant)}/nodes`, body),
  retireNode: (nodeId: string, reason: string) => sendJson<Node>('POST', `/nodes/${enc(nodeId)}/retire`, { reason }),

  fields: (nodeId: string) => getJson<Field[]>(`/nodes/${enc(nodeId)}/fields`),
  series: (nodeId: string, q: { field: string; from?: string; to?: string; time_basis: TimeBasis; max_points?: number }, signal?: AbortSignal) =>
    getJson<Series>(`/nodes/${enc(nodeId)}/series`, q, signal),
  observations: (nodeId: string, q: { from?: string; to?: string; time_basis?: TimeBasis; boot_counter?: number; limit?: number; cursor?: string }) =>
    getJson<ObservationPage>(`/nodes/${enc(nodeId)}/observations`, q),
  observation: (id: number) => getJson<ObservationDetail>(`/observations/${id}`),
  integrity: (nodeId: string, q: { from?: string; to?: string } = {}) =>
    getJson<IntegrityReport>(`/nodes/${enc(nodeId)}/integrity`, q),
  auditEvents: (q: { node_id?: string; severity?: Severity; event_type?: string; limit?: number; cursor?: string }) =>
    getJson<AuditEventPage>('/audit-events', q),
  rawMessages: (q: { node_id?: string; validation_status?: 'ACCEPTED' | 'REJECTED'; classification?: string; boot_counter?: number; sample_sequence?: number; limit?: number; cursor?: string }) =>
    getJson<RawMessagePage>('/raw-messages', q),
  rawMessage: (id: number) => getJson<RawMessageDetail>(`/raw-messages/${id}`),

  /** Devuelve el cuerpo exacto y las cabeceras de procedencia, para verificarlo antes de guardarlo. */
  exportNode: async (nodeId: string, q: { format: 'csv' | 'ndjson'; from?: string; to?: string; time_basis: TimeBasis; include_raw?: boolean; include_duplicates?: boolean }) => {
    const res = await request('GET', `/nodes/${enc(nodeId)}/export`, { query: { ...q, csv_metadata: false } })
    const bytes = new Uint8Array(await res.arrayBuffer())
    return {
      bytes,
      contentType: res.headers.get('Content-Type') ?? 'application/octet-stream',
      sha256: res.headers.get('X-Export-Sha256'),
      query: res.headers.get('X-Export-Query'),
      generatedAt: res.headers.get('X-Export-Generated-At'),
    }
  },
}
