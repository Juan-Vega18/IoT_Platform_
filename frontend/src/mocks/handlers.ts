// Implementación simulada de contract/openapi.yaml con MSW. Solo para desarrollo y capturas.
import { http, HttpResponse, delay } from 'msw'
import type {
  AuditEvent, BootIntegrity, DeviceType, Field, IntegrityReport, Node, NodeHealth, Observation, ObservationDetail,
  RawMessage, RawMessageDetail, Series,
} from '../api/types'
import { bytesToBase64, sha256Hex } from '../lib/bytes'
import {
  H, T0, type BootSpec, type NodeSpec, type ObsRec, dataFor, decodeRawId, deviceTypes, envelopeFor,
  fieldsByType, isStored, lastSeq, nodeById, nodes, observation, obsId, rawId, rawTopic,
  receiverOutage, rejects, rnd, tenants,
} from './data'

const BASE = '*/api/v1'
const te = new TextEncoder()
const iso = (t: number) => new Date(t).toISOString()
const LATENCY = () => delay(import.meta.env.MODE === 'test' ? 0 : 120 + Math.random() * 220)

function problem(status: number, title: string, detail?: string, errors?: { field: string; message: string }[]) {
  return HttpResponse.json({ type: 'about:blank', title, status, detail, errors }, { status, headers: { 'Content-Type': 'application/problem+json' } })
}

// ---------- sesión ----------
const MOCK_PASSWORD = 'demo'
const user = {
  user_id: 1,
  email: 'operador@lab-a.example',
  memberships: [
    { tenant_id: 'lab-a', name: 'Laboratorio A', role: 'owner' as const },
    { tenant_id: 'campo-norte', name: 'Estación Campo Norte', role: 'viewer' as const },
  ],
}
function authed(req: Request) {
  return (req.headers.get('Authorization') ?? '').startsWith('Bearer mock-')
}

// ---------- iteración de observaciones ----------
type Basis = 'server' | 'device'
function stored(n: NodeSpec, b: BootSpec, now: number, sFrom: number, sTo: number): number[] {
  const last = lastSeq(b, n, now)
  const out: number[] = []
  for (let s = Math.max(b.firstSeq, sFrom); s <= Math.min(last, sTo); s++) if (isStored(b, s)) out.push(s)
  return out
}
function obsInRange(n: NodeSpec, from: number, to: number, basis: Basis, now = Date.now()): ObsRec[] {
  const out: ObsRec[] = []
  const margin = 15 * 60_000
  for (const b of n.boots) {
    const sFrom = Math.floor((from - margin - b.start) / n.period_ms)
    const sTo = Math.ceil((to + margin - b.start) / n.period_ms)
    for (const s of stored(n, b, now, sFrom, sTo)) {
      const o = observation(n, b, s)
      const t = basis === 'server' ? o.received : o.deviceUtc
      if (t === null || t < from || t > to || o.received > now) continue
      out.push(o)
    }
  }
  return out.sort((a, z) => (basis === 'server' ? a.received - z.received : a.deviceUtc! - z.deviceUtc!))
}
function lastObs(n: NodeSpec, now = Date.now()): ObsRec | null {
  for (let i = n.boots.length - 1; i >= 0; i--) {
    const b = n.boots[i]!
    for (let s = lastSeq(b, n, now); s >= b.firstSeq; s--) {
      if (!isStored(b, s)) continue
      const o = observation(n, b, s)
      if (o.received <= now) return o
    }
  }
  return null
}

// ---------- integridad ----------
function bootGaps(b: BootSpec, last: number) {
  const gaps: { first_missing: number; last_missing: number; missing_count: number }[] = []
  if (b.firstSeq > 0) gaps.push({ first_missing: 0, last_missing: b.firstSeq - 1, missing_count: b.firstSeq })
  for (const [a, z] of b.missing) if (a <= last) gaps.push({ first_missing: a, last_missing: Math.min(z, last), missing_count: Math.min(z, last) - a + 1 })
  return gaps
}
function bootIntegrity(n: NodeSpec, b: BootSpec, now: number): BootIntegrity | null {
  const last = lastSeq(b, n, now)
  if (last < b.firstSeq) return null
  const gaps = bootGaps(b, last).map((g) => {
    const next = g.last_missing + 1 <= last ? observation(n, b, g.last_missing + 1) : null
    return { ...g, detected_at: next ? iso(next.received) : null }
  })
  const missingInside = gaps.filter((g) => g.first_missing >= b.firstSeq).reduce((a, g) => a + g.missing_count, 0)
  const filled = b.filled.filter(([a]) => a <= last).map(([a, z]) => ({ first_missing: a, last_missing: z, missing_count: z - a + 1, detected_at: iso(observation(n, b, z + 1).received) }))
  return {
    boot_counter: b.boot_counter,
    first_sequence: b.firstSeq,
    last_sequence: last,
    observed: last - b.firstSeq + 1 - missingInside,
    missing_count: gaps.reduce((a, g) => a + g.missing_count, 0),
    gaps,
    filled_gaps: filled,
    duplicates: b.dup.filter((s) => s <= last).length,
    out_of_order: filled.reduce((a, g) => a + g.missing_count, 0),
    conflicts: b.conflict.filter((s) => s <= last).length,
    started_at: iso(observation(n, b, b.firstSeq).received),
    last_received_at: iso(observation(n, b, last).received),
    reset_reason: b.reset_reason,
    firmware: b.firmware,
    boot_regression: !!b.regression,
  }
}
function health(n: NodeSpec, now = Date.now()): { health: NodeHealth; state: Node['state'] } {
  const lo = lastObs(n, now)
  const day = now - 24 * H
  let received = 0, dups = 0, ooo = 0, missing = 0, conflicts = 0
  for (const b of n.boots) {
    const bi = bootIntegrity(n, b, now)
    if (!bi) continue
    missing += bi.missing_count
    conflicts += bi.conflicts
    const s0 = Math.max(b.firstSeq, Math.ceil((day - b.start) / n.period_ms))
    const s1 = lastSeq(b, n, now)
    if (s1 >= s0) received += s1 - s0 + 1 - b.missing.reduce((a, [x, z]) => a + Math.max(0, Math.min(z, s1) - Math.max(x, s0) + 1), 0)
    dups += b.dup.filter((s) => s >= s0 && s <= s1).length
    ooo += b.filled.filter(([a]) => a >= s0 && a <= s1).reduce((a, [x, z]) => a + z - x + 1, 0)
  }
  let status: NodeHealth['status'] = 'never'
  if (n.status === 'retired') status = 'retired'
  else if (lo) {
    const age = now - lo.received
    status = age <= 3 * n.period_ms ? 'receiving' : age <= 30 * n.period_ms ? 'late' : 'silent'
  }
  return {
    health: {
      status,
      expected_period_ms: n.period_ms,
      received_24h: received,
      missing_now: missing,
      duplicates_24h: dups,
      out_of_order_24h: ooo,
      conflicts_total: conflicts,
      rejected_24h: rejects.filter((r) => r.node === n && r.received >= day).length,
      boot_regressions_total: n.boots.filter((b) => b.regression).length,
      time_quality_last: lo ? (lo.timeSource === 'NONE' ? 'NO_DEVICE_TIME' : lo.timeSource === 'ESTIMATED' ? 'UNSYNCED' : 'SYNCED') : undefined,
    },
    state: lo
      ? { last_seen_at: iso(lo.received), last_boot_counter: lo.boot.boot_counter, last_sample_sequence: lo.seq, last_observation_id: obsId(n, lo.boot.boot_counter, lo.seq), firmware: lo.boot.firmware }
      : null,
  }
}
function toNode(n: NodeSpec): Node {
  const h = health(n)
  return {
    node_id: n.node_id, tenant_id: n.tenant_id, alias: n.alias, device_type_id: n.device_type_id,
    device_type_version: n.device_type_version, initial_boot_counter: n.initial_boot_counter, status: n.status,
    created_at: n.created_at, retired_at: n.retired_at, state: h.state, health: h.health, topic: rawTopic(n.tenant_id, n.node_id),
  }
}

// ---------- observaciones ----------
const timeQuality = (o: ObsRec) => (o.timeSource === 'NONE' ? 'NO_DEVICE_TIME' : o.timeSource === 'ESTIMATED' ? 'UNSYNCED' : 'SYNCED') as Observation['time_quality']
async function obsSha(o: ObsRec, variant = 0) {
  return sha256Hex(te.encode(JSON.stringify({ n: o.node.node_id, b: o.boot.boot_counter, s: o.seq, t: o.deviceUtc, d: dataFor(o, variant) })))
}
async function toObservation(o: ObsRec): Promise<Observation> {
  const b = o.boot
  return {
    observation_id: obsId(o.node, b.boot_counter, o.seq), node_id: o.node.node_id, boot_counter: b.boot_counter,
    sample_sequence: o.seq, first_raw_message_id: rawId(o.node, b.boot_counter, o.seq, 0),
    device_type_id: o.node.device_type_id, device_type_version: o.node.device_type_version, schema_version: '1.0',
    delivery_type: o.delivery, time_source: o.timeSource, time_quality: timeQuality(o),
    device_utc_raw: o.deviceUtc === null ? null : iso(o.deviceUtc), device_utc: o.deviceUtc === null ? null : iso(o.deviceUtc),
    device_uptime_ms: o.t - b.start + 2311, time_uncertainty_ms: o.uncertaintyMs,
    server_received_at: iso(o.received), persisted_at: iso(o.persisted), observation_sha256: await obsSha(o),
    data: dataFor(o), receptions: 1 + (b.dup.includes(o.seq) ? 1 : 0) + (b.conflict.includes(o.seq) ? 1 : 0),
    classification: o.classification,
  }
}

// ---------- recepciones crudas ----------
type Reception = RawMessage & { _o?: ObsRec; _r?: number; _rej?: (typeof rejects)[number] }
function receptionsOf(n: NodeSpec, now: number, only?: { boot: number; seq: number }): Reception[] {
  const out: Reception[] = []
  for (const b of n.boots) {
    if (only && b.boot_counter !== only.boot) continue
    const seqs = only ? [only.seq] : stored(n, b, now, b.firstSeq, Number.MAX_SAFE_INTEGER)
    for (const s of seqs) {
      const o = observation(n, b, s)
      if (o.received > now) continue
      const base = {
        receiver_id: 'worker-a', broker_id: 'hivemq-cloud', topic: rawTopic(n.tenant_id, n.node_id), mqtt_qos: 1 as const,
        mqtt_retain: false, payload_sha256: '', validation_status: 'ACCEPTED' as const, rejection_code: null, rejection_detail: null,
        node_id: n.node_id, boot_counter: b.boot_counter, sample_sequence: s, observation_id: obsId(n, b.boot_counter, s),
      }
      const len = 330 + (n.device_type_id === 'enose-v2' ? 330 : 0)
      out.push({ ...base, raw_message_id: rawId(n, b.boot_counter, s, 0), server_received_at: iso(o.received), persisted_at: iso(o.persisted), mqtt_dup: false, payload_size: len, classification: o.classification, _o: o, _r: 0 })
      if (b.dup.includes(s)) {
        const t = o.received + 1800 + Math.round(rnd(s, 7) * 300)
        if (t <= now) out.push({ ...base, raw_message_id: rawId(n, b.boot_counter, s, 1), server_received_at: iso(t), persisted_at: iso(t + 4), mqtt_dup: true, payload_size: len, classification: 'DUPLICATED', _o: o, _r: 1 })
      }
      if (b.conflict.includes(s)) {
        const t = o.received + 2 * H + 4_211
        if (t <= now) out.push({ ...base, raw_message_id: rawId(n, b.boot_counter, s, 2), server_received_at: iso(t), persisted_at: iso(t + 5), mqtt_dup: false, payload_size: len, classification: 'IDENTITY_CONFLICT', _o: o, _r: 2 })
      }
    }
  }
  return out
}
function rejectReception(r: (typeof rejects)[number]): Reception {
  return {
    raw_message_id: r.id, server_received_at: iso(r.received), persisted_at: iso(r.received + 3), receiver_id: 'worker-a',
    broker_id: 'hivemq-cloud', topic: rawTopic(r.tenant, r.topicNode), mqtt_qos: 1, mqtt_retain: false, mqtt_dup: false,
    payload_sha256: '', payload_size: r.payload.length, validation_status: 'REJECTED', rejection_code: r.code,
    rejection_detail: r.detail, node_id: r.node?.node_id ?? r.topicNode, boot_counter: r.boot ?? null,
    sample_sequence: r.seq ?? null, classification: null, observation_id: null, _rej: r,
  }
}
let recCache: { at: number; key: string; list: Reception[] } | null = null
function allReceptions(nodeId: string | null, tenantIds: string[]): Reception[] {
  const now = Date.now()
  const key = `${nodeId}|${tenantIds.join(',')}`
  if (recCache && recCache.key === key && now - recCache.at < 5000) return recCache.list
  const ns = nodes.filter((n) => (nodeId ? n.node_id === nodeId : tenantIds.includes(n.tenant_id)))
  const list = ns.flatMap((n) => receptionsOf(n, now))
  for (const r of rejects) if ((nodeId ? (r.node?.node_id ?? r.topicNode) === nodeId : tenantIds.includes(r.tenant)) && r.received <= now) list.push(rejectReception(r))
  list.sort((a, z) => (a.server_received_at < z.server_received_at ? 1 : -1))
  recCache = { at: now, key, list }
  return list
}
function payloadOf(rec: Reception): Uint8Array {
  if (rec._rej) return rec._rej.payload
  const o = rec._o!
  return te.encode(envelopeFor(o, { attempt: rec._r === 1 ? 2 : 1, variant: rec._r === 2 ? 1 : 0 }))
}
function receptionById(id: number): Reception | null {
  const rej = rejects.find((r) => r.id === id)
  if (rej) return rejectReception(rej)
  const { idx, boot, seq } = decodeRawId(id)
  const n = nodes.find((x) => x.idx === idx)
  const b = n?.boots.find((x) => x.boot_counter === boot)
  if (!n || !b || !isStored(b, seq) || seq > lastSeq(b, n)) return null
  return receptionsOf(n, Date.now(), { boot, seq }).find((x) => x.raw_message_id === id) ?? null
}

// ---------- auditoría ----------
let auditCache: AuditEvent[] | null = null
function auditEvents(): AuditEvent[] {
  if (auditCache) return auditCache
  const ev: Omit<AuditEvent, 'audit_event_id'>[] = []
  const now = Date.now()
  for (const n of nodes) {
    ev.push({ occurred_at: n.created_at, actor_type: 'user', actor_id: 'operador@lab-a.example', event_type: 'NODE_REGISTERED', severity: 'INFO', tenant_id: n.tenant_id, node_id: n.node_id, details: { device_type: `${n.device_type_id} v${n.device_type_version}`, initial_boot_counter: n.initial_boot_counter } })
    if (n.retired_at) ev.push({ occurred_at: n.retired_at, actor_type: 'user', actor_id: 'operador@lab-a.example', event_type: 'NODE_RETIRED', severity: 'INFO', tenant_id: n.tenant_id, node_id: n.node_id, details: { reason: 'Reemplazado por lab-a-env-001' } })
    let prevMax = -1
    for (const b of n.boots) {
      const last = lastSeq(b, n, now)
      if (last < b.firstSeq) continue
      const first = observation(n, b, b.firstSeq)
      const ctx = { tenant_id: n.tenant_id, node_id: n.node_id, actor_type: 'worker' as const, actor_id: 'worker-a' }
      if (b.regression) ev.push({ ...ctx, occurred_at: iso(first.received), event_type: 'BOOT_REGRESSION', severity: 'CRITICAL', raw_message_id: rawId(n, b.boot_counter, b.firstSeq, 0), details: { previous_max_boot_counter: prevMax, received_boot_counter: b.boot_counter, delivery: 'LIVE', hint: 'NVS borrada o firmware reinstalado (ADR-003 §5.4)' } })
      prevMax = Math.max(prevMax, b.boot_counter)
      for (const g of bootGaps(b, last)) {
        if (g.last_missing + 1 > last) continue
        const o = observation(n, b, g.last_missing + 1)
        ev.push({ ...ctx, occurred_at: iso(o.received), event_type: 'SEQUENCE_GAP_DETECTED', severity: 'WARNING', raw_message_id: rawId(n, b.boot_counter, o.seq, 0), observation_id: obsId(n, b.boot_counter, o.seq), details: { boot_counter: b.boot_counter, from: g.first_missing, to: g.last_missing } })
      }
      for (const [a, z] of b.filled) {
        if (z + 1 > last) continue
        const o = observation(n, b, z + 1)
        ev.push({ ...ctx, occurred_at: iso(o.received), event_type: 'SEQUENCE_GAP_DETECTED', severity: 'WARNING', raw_message_id: rawId(n, b.boot_counter, o.seq, 0), details: { boot_counter: b.boot_counter, from: a, to: z } })
        const f = observation(n, b, a)
        ev.push({ ...ctx, occurred_at: iso(f.received), event_type: 'OUT_OF_ORDER_RECEIVED', severity: 'INFO', raw_message_id: rawId(n, b.boot_counter, a, 0), details: { boot_counter: b.boot_counter, from: a, to: z, count: z - a + 1, delivery: 'BACKLOG', note: 'Hueco rellenado' } })
      }
      for (const s of b.dup.filter((x) => x <= last)) {
        const o = observation(n, b, s)
        ev.push({ ...ctx, occurred_at: iso(o.received + 1900), event_type: 'DUPLICATE_RECEIVED', severity: 'INFO', raw_message_id: rawId(n, b.boot_counter, s, 1), observation_id: obsId(n, b.boot_counter, s), details: { boot_counter: b.boot_counter, sample_sequence: s, mqtt_dup: true } })
      }
      for (const s of b.conflict.filter((x) => x <= last)) {
        const o = observation(n, b, s)
        ev.push({ ...ctx, occurred_at: iso(o.received + 2 * H + 4211), event_type: 'IDENTITY_CONFLICT', severity: 'CRITICAL', raw_message_id: rawId(n, b.boot_counter, s, 2), observation_id: obsId(n, b.boot_counter, s), details: { boot_counter: b.boot_counter, sample_sequence: s, canonical_raw_message_id: rawId(n, b.boot_counter, s, 0) } })
      }
    }
  }
  for (const r of rejects) ev.push({ occurred_at: iso(r.received + 3), actor_type: 'worker', actor_id: 'worker-a', event_type: 'MESSAGE_REJECTED', severity: 'WARNING', tenant_id: r.tenant, node_id: r.node?.node_id ?? r.topicNode, raw_message_id: r.id, details: { rejection_code: r.code, ...r.detail } })
  ev.push({ occurred_at: iso(receiverOutage.from), actor_type: 'worker', actor_id: receiverOutage.receiver_id, event_type: 'WORKER_DISCONNECTED', severity: 'WARNING', tenant_id: null, node_id: null, details: { broker_id: 'hivemq-cloud', reason: receiverOutage.reason } })
  ev.push({ occurred_at: iso(receiverOutage.to), actor_type: 'worker', actor_id: receiverOutage.receiver_id, event_type: 'WORKER_CONNECTED', severity: 'INFO', tenant_id: null, node_id: null, details: { broker_id: 'hivemq-cloud', session_present: true } })
  ev.sort((a, z) => (a.occurred_at < z.occurred_at ? -1 : 1))
  auditCache = ev.map((e, i) => ({ ...e, audit_event_id: 1000 + i })).reverse()
  return auditCache
}

// ---------- utilidades de consulta ----------
function q(req: Request) {
  return new URL(req.url).searchParams
}
function range(sp: URLSearchParams, defH = 24) {
  const now = Date.now()
  const to = sp.get('to') ? Date.parse(sp.get('to')!) : now
  const from = sp.get('from') ? Date.parse(sp.get('from')!) : to - defH * H
  return { from, to }
}
function page<T>(list: T[], sp: URLSearchParams) {
  const limit = Math.min(1000, Number(sp.get('limit') ?? 100))
  const offset = Number(sp.get('cursor') ?? 0)
  const items = list.slice(offset, offset + limit)
  return { items, next_cursor: offset + limit < list.length ? String(offset + limit) : null }
}
function fieldsOf(n: NodeSpec): Field[] {
  return (fieldsByType[n.device_type_id] ?? []).map((f) => ({ path: f.path, type: 'number', unit: f.unit, description: f.description }))
}
function fieldIndex(n: NodeSpec, path: string) {
  return (fieldsByType[n.device_type_id] ?? []).findIndex((f) => f.path === path)
}
function valueAt(o: ObsRec, path: string): number | null {
  let cur: unknown = dataFor(o)
  for (const p of path.split('.')) cur = cur && typeof cur === 'object' ? (cur as Record<string, unknown>)[p] : undefined
  return typeof cur === 'number' ? cur : null
}

/** Reducción min/max por cubeta con puntos reales; los null se conservan (son cortes, no huecos). */
export function downsample(points: Series['points'], max: number): Series['points'] {
  if (points.length <= max) return points
  const buckets = Math.max(1, Math.floor(max / 2))
  const size = points.length / buckets
  const out: Series['points'] = []
  for (let i = 0; i < buckets; i++) {
    const chunk = points.slice(Math.floor(i * size), Math.floor((i + 1) * size))
    let lo: Series['points'][number] | null = null
    let hi: Series['points'][number] | null = null
    let nul: Series['points'][number] | null = null
    for (const p of chunk) {
      if (p[1] === null) { nul ??= p; continue }
      if (!lo || p[1]! < lo[1]!) lo = p
      if (!hi || p[1]! > hi[1]!) hi = p
    }
    const picked = [lo, hi, nul].filter((p): p is Series['points'][number] => !!p)
    picked.sort((a, z) => a[0] - z[0])
    for (const p of picked) if (out[out.length - 1] !== p) out.push(p)
  }
  return out
}

const tenantIdsOf = () => user.memberships.map((m) => m.tenant_id)

export const handlers = [
  http.post(`${BASE}/auth/login`, async ({ request }) => {
    await LATENCY()
    const body = (await request.json()) as { email?: string; password?: string }
    if (!body.email || body.password !== MOCK_PASSWORD) return problem(401, 'Correo o contraseña incorrectos', 'Revisa los datos e inténtalo de nuevo.')
    return HttpResponse.json({
      access_token: `mock-${Math.random().toString(36).slice(2)}`, token_type: 'bearer', refresh_token: 'mock-refresh',
      expires_at: iso(Date.now() + 15 * 60_000), user: { ...user, email: body.email },
    })
  }),
  http.post(`${BASE}/auth/refresh`, () => HttpResponse.json({ access_token: `mock-${Math.random().toString(36).slice(2)}`, refresh_token: 'mock-refresh' })),
  http.post(`${BASE}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
  http.get(`${BASE}/auth/me`, ({ request }) => (authed(request) ? HttpResponse.json(user) : problem(401, 'Sesión no válida'))),

  http.get(`${BASE}/device-types`, async () => {
    await LATENCY()
    const out: DeviceType[] = await Promise.all(
      deviceTypes.map(async (d) => ({ ...d, schema_sha256: await sha256Hex(te.encode(JSON.stringify(d.data_schema))), node_count: nodes.filter((n) => n.device_type_id === d.device_type_id && n.device_type_version === d.version).length })),
    )
    return HttpResponse.json(out.sort((a, z) => a.device_type_id.localeCompare(z.device_type_id) || z.version - a.version))
  }),
  http.post(`${BASE}/device-types`, async ({ request }) => {
    await LATENCY()
    const b = (await request.json()) as { device_type_id?: string; version?: number; description?: string; data_schema?: unknown }
    const errors: { field: string; message: string }[] = []
    if (!b.device_type_id || !/^[a-z0-9][a-z0-9-]{2,63}$/.test(b.device_type_id)) errors.push({ field: 'device_type_id', message: 'De 3 a 64 caracteres: minúsculas, dígitos y guiones; empieza por letra o dígito.' })
    const s = b.data_schema as Record<string, unknown> | undefined
    if (!s || typeof s !== 'object' || s.type !== 'object') errors.push({ field: 'data_schema', message: 'Debe ser un JSON Schema 2020-12 con "type": "object".' })
    if (errors.length) return problem(422, 'Datos no válidos', undefined, errors)
    const latest = Math.max(0, ...deviceTypes.filter((d) => d.device_type_id === b.device_type_id).map((d) => d.version))
    if (b.version !== latest + 1) return problem(409, 'Versión no consecutiva', `La siguiente versión de ${b.device_type_id} es ${latest + 1}. Una versión publicada no se edita.`, [{ field: 'version', message: `Debe ser ${latest + 1}.` }])
    const rec = { device_type_id: b.device_type_id!, version: b.version!, description: b.description ?? null, data_schema: s!, created_at: iso(Date.now()) }
    deviceTypes.push(rec)
    auditCache = null
    return HttpResponse.json({ ...rec, schema_sha256: await sha256Hex(te.encode(JSON.stringify(s))), node_count: 0 }, { status: 201 })
  }),

  http.get(`${BASE}/tenants/:tenant/nodes`, async ({ params, request }) => {
    await LATENCY()
    const st = q(request).get('status') ?? 'active'
    const list = nodes.filter((n) => n.tenant_id === params.tenant && (st === 'all' || n.status === st)).map(toNode)
    return HttpResponse.json(list)
  }),
  http.post(`${BASE}/tenants/:tenant/nodes`, async ({ params, request }) => {
    await LATENCY()
    const b = (await request.json()) as { node_id?: string; alias?: string; device_type_id?: string; device_type_version?: number; initial_boot_counter?: number }
    const errors: { field: string; message: string }[] = []
    if (!b.node_id || !/^[a-z0-9][a-z0-9-]{2,63}$/.test(b.node_id)) errors.push({ field: 'node_id', message: 'De 3 a 64 caracteres: minúsculas, dígitos y guiones; empieza por letra o dígito.' })
    if (!deviceTypes.some((d) => d.device_type_id === b.device_type_id && d.version === b.device_type_version)) errors.push({ field: 'device_type_id', message: 'Elige un tipo de dispositivo publicado.' })
    if (errors.length) return problem(422, 'Datos no válidos', undefined, errors)
    if (nodes.some((n) => n.node_id === b.node_id)) return problem(409, 'Identificador en uso', `${b.node_id} ya existe o existió. Un node_id nunca se reutiliza, ni siquiera tras una baja.`, [{ field: 'node_id', message: 'Ya existe o existió.' }])
    const spec: NodeSpec = {
      idx: nodes.length, node_id: b.node_id!, alias: b.alias || null, tenant_id: String(params.tenant), device_type_id: b.device_type_id!,
      device_type_version: b.device_type_version!, period_ms: 10_000, initial_boot_counter: b.initial_boot_counter ?? 0,
      created_at: iso(Date.now()), status: 'active', retired_at: null, boots: [],
    }
    nodes.push(spec)
    auditCache = null
    const pw = bytesToBase64(crypto.getRandomValues(new Uint8Array(24))).replace(/[+/=]/g, (c) => ({ '+': '-', '/': '_', '=': '' })[c]!)
    return HttpResponse.json(
      { node: toNode(spec), mqtt: { client_id: spec.node_id, username: `${spec.tenant_id}:${spec.node_id}`, password: pw, topic: rawTopic(spec.tenant_id, spec.node_id), host: 'broker.example', port: 8883, tls: true } },
      { status: 201 },
    )
  }),
  http.get(`${BASE}/nodes/:id`, async ({ params }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    return n ? HttpResponse.json(toNode(n)) : problem(404, 'Nodo no encontrado', `No existe ${String(params.id)}.`)
  }),
  http.post(`${BASE}/nodes/:id/retire`, async ({ params }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    if (!n) return problem(404, 'Nodo no encontrado')
    n.status = 'retired'
    n.retired_at = iso(Date.now())
    auditCache = null
    return HttpResponse.json(toNode(n))
  }),

  http.get(`${BASE}/nodes/:id/fields`, async ({ params }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    return n ? HttpResponse.json(fieldsOf(n)) : problem(404, 'Nodo no encontrado')
  }),
  http.get(`${BASE}/nodes/:id/series`, async ({ params, request }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    if (!n) return problem(404, 'Nodo no encontrado')
    const sp = q(request)
    const field = sp.get('field') ?? ''
    const fi = fieldIndex(n, field)
    if (fi < 0) return problem(422, 'Campo desconocido', `${field} no es un campo numérico de ${n.device_type_id}.`)
    const basis = (sp.get('time_basis') ?? 'server') as Basis
    const { from, to } = range(sp)
    const obs = obsInRange(n, from, to, basis)
    const tOf = (o: ObsRec) => (basis === 'server' ? o.received : o.deviceUtc!)
    const all: Series['points'] = obs.map((o) => [tOf(o), valueAt(o, field), o.boot.boot_counter, o.seq, obsId(n, o.boot.boot_counter, o.seq)])
    const max = Number(sp.get('max_points') ?? 4000)
    const boots = n.boots
      .map((b) => ({ b, first: obs.find((o) => o.boot === b) }))
      .filter((x) => x.first && x.first.seq === x.b.firstSeq)
      .map((x) => ({ boot_counter: x.b.boot_counter, first_t_ms: tOf(x.first!) }))
    // huecos actuales con los instantes de sus vecinos, para sombrearlos
    const gaps: Series['gaps'] = []
    for (const b of n.boots) {
      const last = lastSeq(b, n)
      for (const g of bootGaps(b, last)) {
        const before = g.first_missing - 1 >= b.firstSeq ? observation(n, b, g.first_missing - 1) : null
        const after = g.last_missing + 1 <= last ? observation(n, b, g.last_missing + 1) : null
        // como la API real: instantes de las vecinas, null si no hay vecina o no tiene reloj
        const a = before && (basis === 'server' || before.deviceUtc !== null) ? tOf(before) : null
        const z = after && (basis === 'server' || after.deviceUtc !== null) ? tOf(after) : null
        if (a === null && z === null) continue
        if ((z ?? a!) < from || (a ?? z!) > to) continue
        gaps.push({ boot_counter: b.boot_counter, from_seq: g.first_missing, to_seq: g.last_missing, missing_count: g.missing_count, from_t_ms: a, to_t_ms: z })
      }
    }
    const f = fieldsOf(n)[fi]!
    const body: Series = { node_id: n.node_id, field: f, time_basis: basis, downsampled: all.length > max, reduction: all.length > max ? 'minmax' : null, total_points: all.length, points: downsample(all, max), boots, gaps, gaps_truncated: false }
    return HttpResponse.json(body)
  }),
  http.get(`${BASE}/nodes/:id/observations`, async ({ params, request }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    if (!n) return problem(404, 'Nodo no encontrado')
    const sp = q(request)
    const { from, to } = range(sp, 48)
    const boot = sp.get('boot_counter')
    let list = obsInRange(n, from, to, (sp.get('time_basis') ?? 'server') as Basis)
    if (boot) list = list.filter((o) => o.boot.boot_counter === Number(boot))
    list.sort((a, z) => z.boot.boot_counter - a.boot.boot_counter || z.seq - a.seq)
    const p = page(list, sp)
    return HttpResponse.json({ items: await Promise.all(p.items.map(toObservation)), next_cursor: p.next_cursor })
  }),
  http.get(`${BASE}/observations/:oid`, async ({ params }) => {
    await LATENCY()
    const oid = Number(params.oid)
    const seq = oid % 1_000_000
    const nb = (oid - seq) / 1_000_000
    const n = nodes.find((x) => x.idx === Math.floor(nb / 1000))
    const b = n?.boots.find((x) => x.boot_counter === nb % 1000)
    if (!n || !b || !isStored(b, seq) || seq > lastSeq(b, n)) return problem(404, 'Observación no encontrada')
    const o = observation(n, b, seq)
    const list = receptionsOf(n, Date.now(), { boot: b.boot_counter, seq })
    const reception_list: ObservationDetail['reception_list'] = await Promise.all(list.map(async ({ _o, _r, _rej, ...r }) => {
      const bytes = payloadOf({ ...r, _o, _r, _rej })
      return {
        raw_message_id: r.raw_message_id, server_received_at: r.server_received_at, receiver_id: r.receiver_id, broker_id: r.broker_id,
        mqtt_dup: r.mqtt_dup, mqtt_retain: r.mqtt_retain, payload_sha256: await sha256Hex(bytes), payload_size: bytes.length,
        classification: r.classification ?? 'NEW',
      }
    }))
    return HttpResponse.json({ ...(await toObservation(o)), reception_list, reception_list_truncated: false })
  }),
  http.get(`${BASE}/nodes/:id/integrity`, async ({ params }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    if (!n) return problem(404, 'Nodo no encontrado')
    const now = Date.now()
    const boots = n.boots.map((b) => bootIntegrity(n, b, now)).filter((b): b is BootIntegrity => !!b)
    const sum = (k: 'observed' | 'missing_count' | 'duplicates' | 'out_of_order' | 'conflicts') => boots.reduce((a, b) => a + b[k], 0)
    const report: IntegrityReport = {
      node_id: n.node_id, generated_at: iso(now), boots: boots.slice().reverse(),
      totals: { observed: sum('observed'), missing: sum('missing_count'), duplicates: sum('duplicates'), out_of_order: sum('out_of_order'), conflicts: sum('conflicts'), rejected: rejects.filter((r) => r.node === n).length, boots: boots.length },
      receiver_outages: n.boots.length ? [{ from: iso(receiverOutage.from), to: iso(receiverOutage.to), receiver_id: receiverOutage.receiver_id, reason: receiverOutage.reason }] : [],
    }
    return HttpResponse.json(report)
  }),
  http.get(`${BASE}/audit-events`, async ({ request }) => {
    await LATENCY()
    const sp = q(request)
    const node = sp.get('node_id')
    const sev = sp.get('severity')
    const type = sp.get('event_type')
    const tids = tenantIdsOf()
    const list = auditEvents().filter((e) => (!node || e.node_id === node || (e.node_id === null && !!nodeById(node)?.boots.length)) && (!sev || e.severity === sev) && (!type || e.event_type === type) && (e.tenant_id === null || tids.includes(e.tenant_id!)))
    return HttpResponse.json(page(list, sp))
  }),
  http.get(`${BASE}/raw-messages`, async ({ request }) => {
    await LATENCY()
    const sp = q(request)
    let list = allReceptions(sp.get('node_id'), tenantIdsOf())
    const vs = sp.get('validation_status'), cl = sp.get('classification'), bc = sp.get('boot_counter'), sq = sp.get('sample_sequence')
    if (vs) list = list.filter((r) => r.validation_status === vs)
    if (cl) list = list.filter((r) => r.classification === cl)
    if (bc) list = list.filter((r) => r.boot_counter === Number(bc))
    if (sq) list = list.filter((r) => r.sample_sequence === Number(sq))
    const p = page(list, sp)
    const items = await Promise.all(p.items.map(async ({ _o, _r, _rej, ...r }) => {
      const bytes = payloadOf({ ...r, _o, _r, _rej })
      return { ...r, payload_size: bytes.length, payload_sha256: await sha256Hex(bytes) }
    }))
    return HttpResponse.json({ items, next_cursor: p.next_cursor })
  }),
  http.get(`${BASE}/raw-messages/:rid`, async ({ params }) => {
    await LATENCY()
    const rec = receptionById(Number(params.rid))
    if (!rec) return problem(404, 'Recepción no encontrada')
    const { _o, _r, _rej, ...r } = rec
    const bytes = payloadOf(rec)
    const detail: RawMessageDetail = {
      ...r, payload_size: bytes.length, payload_sha256: await sha256Hex(bytes), payload_base64: bytesToBase64(bytes),
      observation_sha256: _o ? await obsSha(_o, _r === 2 ? 1 : 0) : null,
      canonical_raw_message_id: _o && _r ? rawId(_o.node, _o.boot.boot_counter, _o.seq, 0) : null,
    }
    return HttpResponse.json(detail)
  }),
  http.get(`${BASE}/nodes/:id/export`, async ({ params, request }) => {
    await LATENCY()
    const n = nodeById(String(params.id))
    if (!n) return problem(404, 'Nodo no encontrado')
    const sp = q(request)
    const format = sp.get('format') === 'ndjson' ? 'ndjson' : 'csv'
    const basis = (sp.get('time_basis') ?? 'server') as Basis
    const includeRaw = sp.get('include_raw') === 'true'
    const { from, to } = range(sp)
    const obs = obsInRange(n, from, to, basis)
    const fs = fieldsOf(n)
    let body: string
    if (format === 'csv') {
      const head = ['node_id', 'boot_counter', 'sample_sequence', 'observation_id', 'device_utc', 'time_quality', 'server_received_at', 'persisted_at', 'delivery_type', 'classification', ...fs.map((f) => `data.${f.path}`)]
      const rows = obs.map((o) => [n.node_id, o.boot.boot_counter, o.seq, obsId(n, o.boot.boot_counter, o.seq), o.deviceUtc === null ? '' : iso(o.deviceUtc), timeQuality(o), iso(o.received), iso(o.persisted), o.delivery, o.classification, ...fs.map((f) => valueAt(o, f.path) ?? '')].join(','))
      body = [head.join(','), ...rows].join('\n') + '\n'
    } else {
      const lines = await Promise.all(obs.map(async (o) => {
        const line: Record<string, unknown> = { node_id: n.node_id, boot_counter: o.boot.boot_counter, sample_sequence: o.seq, observation_id: obsId(n, o.boot.boot_counter, o.seq), device_utc: o.deviceUtc === null ? null : iso(o.deviceUtc), time_quality: timeQuality(o), server_received_at: iso(o.received), persisted_at: iso(o.persisted), delivery_type: o.delivery, classification: o.classification, data: dataFor(o) }
        if (includeRaw) {
          const bytes = te.encode(envelopeFor(o))
          line.payload_base64 = bytesToBase64(bytes)
          line.payload_sha256 = await sha256Hex(bytes)
        }
        return JSON.stringify(line)
      }))
      body = lines.join('\n') + '\n'
    }
    const bytes = te.encode(body)
    const canonical = [...sp.entries()].filter(([k]) => k !== 'csv_metadata').sort(([a], [z]) => a.localeCompare(z)).map(([k, v]) => `${k}=${v}`).join('&')
    return new HttpResponse(bytes, {
      headers: {
        'Content-Type': format === 'csv' ? 'text/csv; charset=utf-8' : 'application/x-ndjson',
        'X-Export-Sha256': await sha256Hex(bytes), 'X-Export-Query': `node_id=${n.node_id}&${canonical}`, 'X-Export-Generated-At': iso(Date.now()),
      },
    })
  }),
]

export const mockInfo = { password: MOCK_PASSWORD, email: user.email, tenants, T0 }
