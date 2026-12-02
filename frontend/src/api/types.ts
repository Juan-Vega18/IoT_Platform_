// Tipos de la API real. schema.d.ts se genera desde backend/openapi.json con `npm run api:types`
// (no se edita a mano); `npm run api:check` falla si no está al día.
import type { components, paths } from './schema'

type S = components['schemas']

export type Session = S['Session']
export type User = S['User']
export type Membership = S['Membership']
export type Role = Membership['role']
export type DeviceType = S['DeviceType']
export type DeviceTypeCreate = S['DeviceTypeCreate']
export type Node = S['Node']
export type NodeHealth = S['NodeHealth']
export type NodeCreate = S['NodeCreate']
export type NodeCreated = S['NodeCreated']
export type Field = S['Field_']
export type Series = S['Series']
export type SeriesPoint = Series['points'][number]
export type Observation = S['Observation']
export type ObservationPage = S['ObservationPage']
export type ObservationDetail = S['ObservationDetail']
export type ObservationReception = S['Reception']
export type IntegrityReport = S['IntegrityReport']
export type BootIntegrity = S['BootIntegrity']
export type Gap = S['Gap']
export type AuditEvent = S['app__queries__schemas__AuditEvent']
export type AuditEventPage = S['app__queries__schemas__AuditEventPage']
export type RawMessage = S['RawMessage']
export type RawMessageDetail = S['RawMessageDetail']
export type RawMessagePage = S['RawMessagePage']
export type Classification = S['Classification']
export type TimeQuality = S['TimeQuality']
export type ValidationStatus = S['ValidationStatus']
export type ExportFormat = S['ExportFormat']
export type Problem = S['Problem']
export type TimeBasis = 'server' | 'device'

// La API los entrega como texto (no como enum en el OpenAPI). La interfaz conoce estos valores
// (ADR-004/005) y muestra cualquier otro tal cual; ver `known()` en lib/labels.ts.
export type HealthStatus = 'receiving' | 'late' | 'silent' | 'never' | 'retired'
export type Severity = 'INFO' | 'WARNING' | 'CRITICAL'
export type RejectionCode =
  | 'PAYLOAD_TOO_LARGE' | 'INVALID_UTF8' | 'INVALID_JSON' | 'DUPLICATE_KEYS' | 'ENVELOPE_INVALID'
  | 'UNSUPPORTED_SCHEMA_VERSION' | 'TOPIC_INVALID' | 'TOPIC_NODE_MISMATCH' | 'TOPIC_TENANT_MISMATCH'
  | 'UNKNOWN_NODE' | 'NODE_RETIRED' | 'DEVICE_TYPE_MISMATCH' | 'DATA_SCHEMA_INVALID' | 'TIME_INCONSISTENT'

/** Parámetros de consulta de un GET de la API, tal como los declara backend/openapi.json. */
export type GetQuery<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer Q } } } ? NonNullable<Q> : never
