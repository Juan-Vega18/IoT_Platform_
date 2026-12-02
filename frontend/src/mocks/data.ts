/**
 * Datos SIMULADOS para el contrato mock. Deterministas: la misma semilla produce los mismos
 * valores, huecos, duplicados y conflictos en cada carga, de modo que las capturas y los tests
 * son reproducibles. Nada de esto es una medición real y la interfaz lo dice en pantalla.
 *
 * Reproduce los fenómenos de ADR-004 §3 para poder ver cada estado de la interfaz:
 * NEW, GAP (incluido el inicio de arranque con secuencia > 0), OUT_OF_ORDER (BACKLOG que rellena
 * un hueco), DUPLICATED, IDENTITY_CONFLICT, BOOT_REGRESSION, rechazos y una caída del receptor
 * (con QoS 1 y sesión persistente los mensajes llegan tarde, pero no se pierden).
 */
import generic from '../../../docs/contracts/v1/device-types/generic-env.v1.schema.json'
import enose from '../../../docs/contracts/v1/device-types/enose-v2.v1.schema.json'

export const H = 3_600_000
export const MIN = 60_000

// ---------- aleatoriedad determinista ----------
export function hash32(...xs: number[]): number {
  let h = 0x811c9dc5
  for (const x of xs) {
    let v = Math.floor(x) | 0
    for (let i = 0; i < 4; i++) {
      h ^= v & 0xff
      h = Math.imul(h, 0x01000193)
      v >>>= 8
    }
  }
  h ^= h >>> 15
  h = Math.imul(h, 0x2c1b3c6d)
  h ^= h >>> 12
  return h >>> 0
}
/** Uniforme en [0, 1) a partir de una tupla. */
export function rnd(...xs: number[]): number {
  return hash32(...xs) / 4294967296
}

// ---------- catálogo ----------
export type Tenant = { tenant_id: string; name: string }
export const tenants: Tenant[] = [
  { tenant_id: 'lab-a', name: 'Laboratorio A' },
  { tenant_id: 'campo-norte', name: 'Estación Campo Norte' },
]

export type DeviceTypeRec = {
  device_type_id: string
  version: number
  description: string | null
  data_schema: Record<string, unknown>
  created_at: string
}
export const deviceTypes: DeviceTypeRec[] = [
  {
    device_type_id: 'generic-env',
    version: 1,
    description: 'Nodo ambiental mínimo: temperatura, humedad relativa y presión.',
    data_schema: generic as Record<string, unknown>,
    created_at: '2026-12-02T12:10:00.000Z',
  },
  {
    device_type_id: 'enose-v2',
    version: 1,
    description: 'Perfil del nodo E-NOSE Fase II: ADC, sensores MQ y ambiente.',
    data_schema: enose as Record<string, unknown>,
    created_at: '2026-12-02T12:10:00.000Z',
  },
]

export type FieldSpec = { path: string; unit: string; base: number; amp: number; noise: number; digits: number; description: string }
export const fieldsByType: Record<string, FieldSpec[]> = {
  'generic-env': [
    { path: 'temperature_c', unit: '°C', base: 21.4, amp: 1.6, noise: 0.05, digits: 2, description: 'Temperatura del aire' },
    { path: 'relative_humidity_pct', unit: '%', base: 46, amp: 6, noise: 0.3, digits: 1, description: 'Humedad relativa' },
    { path: 'pressure_pa', unit: 'Pa', base: 100830, amp: 140, noise: 4, digits: 0, description: 'Presión absoluta' },
  ],
  'enose-v2': [
    { path: 'environment.temperature_c', unit: '°C', base: 23.1, amp: 1.2, noise: 0.04, digits: 2, description: 'Temperatura de la cámara' },
    { path: 'environment.relative_humidity_pct', unit: '%', base: 41, amp: 4, noise: 0.25, digits: 1, description: 'Humedad de la cámara' },
    { path: 'mq.0.rs_ohms', unit: 'Ω', base: 18200, amp: 2600, noise: 90, digits: 0, description: 'Resistencia del sensor MQ-135' },
    { path: 'mq.1.rs_ohms', unit: 'Ω', base: 9400, amp: 1500, noise: 60, digits: 0, description: 'Resistencia del sensor MQ-3' },
    { path: 'adc.channels.0.voltage_v', unit: 'V', base: 1.92, amp: 0.21, noise: 0.004, digits: 4, description: 'Tensión del canal 0 del ADC' },
  ],
}

// ---------- nodos y arranques ----------
export type Range = [number, number]
export type BootSpec = {
  boot_counter: number
  start: number // ms epoch del instante de la secuencia 0 (aunque no llegue)
  end?: number // ms epoch del último muestreo; ausente = arranque en curso
  firstSeq: number
  firmware: string
  reset_reason: string
  missing: Range[]
  filled: Range[] // fueron hueco y llegaron después como BACKLOG
  dup: number[] // llegan dos veces con la misma huella
  conflict: number[] // llega una segunda versión con contenido distinto
  nulls: Range[] // el sensor devolvió null (READ_ERROR): no es hueco
  estimated: Range[] // reloj ESTIMATED antes del NTP
  timeSource: 'NTP' | 'NONE'
  regression?: boolean
}
export type NodeSpec = {
  idx: number
  node_id: string
  alias: string | null
  tenant_id: string
  device_type_id: string
  device_type_version: number
  period_ms: number
  initial_boot_counter: number
  created_at: string
  status: 'active' | 'retired'
  retired_at: string | null
  boots: BootSpec[]
}

/** Instante de referencia del mock. Los arranques "en curso" crecen con el reloj real. */
export const T0 = Math.floor(Date.now() / 1000) * 1000
const ago = (h: number) => T0 - h * H

function boot(p: Partial<BootSpec> & Pick<BootSpec, 'boot_counter' | 'start'>): BootSpec {
  return {
    firstSeq: 0,
    firmware: '1.4.0',
    reset_reason: 'POWERON',
    missing: [],
    filled: [],
    dup: [],
    conflict: [],
    nulls: [],
    estimated: [[0, 11]],
    timeSource: 'NTP',
    ...p,
  }
}

/** Caída del receptor (WORKER_DISCONNECTED → CONNECTED). Con sesión persistente, lo publicado en esa ventana llega al reconectar. */
export const receiverOutage = { from: ago(26.2), to: ago(26.2) + 6 * MIN + 14_000, receiver_id: 'worker-a', reason: 'Keep-alive vencido (0x8D)' }

export const nodes: NodeSpec[] = [
  {
    idx: 0, node_id: 'lab-a-env-001', alias: 'Sala de balanzas', tenant_id: 'lab-a',
    device_type_id: 'generic-env', device_type_version: 1, period_ms: 10_000, initial_boot_counter: 0,
    created_at: new Date(ago(400)).toISOString(), status: 'active', retired_at: null,
    boots: [
      boot({ boot_counter: 11, start: ago(52), end: ago(31.5), reset_reason: 'POWERON', dup: [912, 3301], missing: [[6200, 6211]] }),
      boot({
        boot_counter: 12, start: ago(31.4), reset_reason: 'BROWNOUT', firmware: '1.4.1',
        missing: [[2400, 2417]], filled: [[5100, 5160]], dup: [777, 1998, 4004, 8123], conflict: [7311],
        nulls: [[8000, 8030]],
      }),
    ],
  },
  {
    idx: 1, node_id: 'lab-a-env-002', alias: 'Cámara climática', tenant_id: 'lab-a',
    device_type_id: 'generic-env', device_type_version: 1, period_ms: 10_000, initial_boot_counter: 0,
    created_at: new Date(ago(400)).toISOString(), status: 'active', retired_at: null,
    boots: [boot({ boot_counter: 4, start: ago(48), firmware: '1.4.1' })],
  },
  {
    idx: 2, node_id: 'enose-01', alias: 'Nariz electrónica 1', tenant_id: 'lab-a',
    device_type_id: 'enose-v2', device_type_version: 1, period_ms: 5_000, initial_boot_counter: 37,
    created_at: new Date(ago(300)).toISOString(), status: 'active', retired_at: null,
    boots: [
      boot({ boot_counter: 41, start: ago(40), end: ago(27), firmware: '2.3.0', reset_reason: 'POWERON', estimated: [[0, 29]], dup: [4400] }),
      boot({ boot_counter: 42, start: ago(26.9), end: ago(9.1), firmware: '2.3.0', reset_reason: 'TASK_WDT', estimated: [[0, 29]], filled: [[3020, 3100]] }),
      boot({ boot_counter: 43, start: ago(9), firmware: '2.3.1', reset_reason: 'BROWNOUT', firstSeq: 4, estimated: [[4, 33]], missing: [[1500, 1502]] }),
    ],
  },
  {
    idx: 3, node_id: 'enose-02', alias: 'Nariz electrónica 2', tenant_id: 'lab-a',
    device_type_id: 'enose-v2', device_type_version: 1, period_ms: 5_000, initial_boot_counter: 0,
    created_at: new Date(ago(300)).toISOString(), status: 'active', retired_at: null,
    boots: [boot({ boot_counter: 19, start: ago(30), end: T0 - 65_000, firmware: '2.3.1', estimated: [[0, 29]], dup: [10050, 10051] })],
  },
  {
    idx: 4, node_id: 'enose-03', alias: 'Nariz electrónica 3', tenant_id: 'lab-a',
    device_type_id: 'enose-v2', device_type_version: 1, period_ms: 5_000, initial_boot_counter: 0,
    created_at: new Date(ago(300)).toISOString(), status: 'active', retired_at: null,
    boots: [
      boot({ boot_counter: 9, start: ago(36), end: ago(20), firmware: '2.3.0' }),
      boot({ boot_counter: 7, start: ago(19.9), end: ago(5.2), firmware: '2.3.0', reset_reason: 'POWERON', timeSource: 'NONE', estimated: [], regression: true }),
    ],
  },
  {
    idx: 5, node_id: 'lab-a-env-003', alias: 'Pasillo norte', tenant_id: 'lab-a',
    device_type_id: 'generic-env', device_type_version: 1, period_ms: 10_000, initial_boot_counter: 0,
    created_at: new Date(ago(2)).toISOString(), status: 'active', retired_at: null, boots: [],
  },
  {
    idx: 6, node_id: 'lab-a-env-000', alias: 'Prototipo de banco', tenant_id: 'lab-a',
    device_type_id: 'generic-env', device_type_version: 1, period_ms: 10_000, initial_boot_counter: 0,
    created_at: new Date(ago(900)).toISOString(), status: 'retired', retired_at: new Date(ago(44)).toISOString(),
    boots: [boot({ boot_counter: 2, start: ago(50), end: ago(45), firmware: '1.3.9' })],
  },
  {
    idx: 7, node_id: 'cn-met-01', alias: 'Mástil meteorológico', tenant_id: 'campo-norte',
    device_type_id: 'generic-env', device_type_version: 1, period_ms: 60_000, initial_boot_counter: 0,
    created_at: new Date(ago(700)).toISOString(), status: 'active', retired_at: null,
    boots: [boot({ boot_counter: 3, start: ago(47), missing: [[1200, 1239]] })],
  },
]

export function nodeById(id: string): NodeSpec | undefined {
  return nodes.find((n) => n.node_id === id)
}

// ---------- geometría de un arranque ----------
const inRanges = (s: number, rs: Range[]) => rs.some(([a, b]) => s >= a && s <= b)

/** Última secuencia muestreada del arranque, según el reloj actual. */
export function lastSeq(b: BootSpec, n: NodeSpec, now = Date.now()): number {
  const end = b.end ?? now - 400
  return Math.max(b.firstSeq - 1, Math.floor((end - b.start) / n.period_ms))
}
export function sampleTime(b: BootSpec, n: NodeSpec, s: number): number {
  return b.start + s * n.period_ms + Math.round((rnd(n.idx, b.boot_counter, s, 1) - 0.5) * 6)
}
export function isStored(b: BootSpec, s: number): boolean {
  return s >= b.firstSeq && !inRanges(s, b.missing)
}

export type ObsRec = {
  node: NodeSpec
  boot: BootSpec
  seq: number
  t: number // instante real de muestreo
  deviceUtc: number | null
  timeSource: 'NTP' | 'ESTIMATED' | 'NONE'
  received: number
  persisted: number
  delivery: 'LIVE' | 'BACKLOG'
  classification: 'NEW' | 'GAP' | 'OUT_OF_ORDER'
  uncertaintyMs: number | null
}

export function obsId(n: NodeSpec, bootCounter: number, s: number): number {
  return (n.idx * 1000 + bootCounter) * 1_000_000 + s
}
export function rawId(n: NodeSpec, bootCounter: number, s: number, r: number): number {
  return obsId(n, bootCounter, s) * 4 + r
}
export function decodeRawId(id: number): { idx: number; boot: number; seq: number; r: number } {
  const r = id % 4
  const o = (id - r) / 4
  const seq = o % 1_000_000
  const nb = (o - seq) / 1_000_000
  return { idx: Math.floor(nb / 1000), boot: nb % 1000, seq, r }
}

export function observation(n: NodeSpec, b: BootSpec, s: number): ObsRec {
  const t = sampleTime(b, n, s)
  const estimated = inRanges(s, b.estimated)
  const timeSource = b.timeSource === 'NONE' ? 'NONE' : estimated ? 'ESTIMATED' : 'NTP'
  const deviceUtc =
    timeSource === 'NONE' ? null : timeSource === 'ESTIMATED' ? t + 180 + s * 9 : t + Math.round((rnd(n.idx, s, 2) - 0.5) * 8)
  let received = t + 45 + Math.round(rnd(n.idx, b.boot_counter, s, 3) * 140)
  let delivery: ObsRec['delivery'] = 'LIVE'
  let classification: ObsRec['classification'] = 'NEW'
  const filled = b.filled.find(([a, z]) => s >= a && s <= z)
  if (filled) {
    delivery = 'BACKLOG'
    classification = 'OUT_OF_ORDER'
    received = sampleTime(b, n, filled[1] + 1) + 95_000 + (s - filled[0]) * 23
  } else if (received >= receiverOutage.from && received < receiverOutage.to) {
    // publicado durante la caída del receptor: el broker lo retiene y lo entrega al reconectar
    received = receiverOutage.to + 300 + (s % 997) * 3
  }
  if (s === b.firstSeq && s > 0) classification = 'GAP'
  if (b.missing.some(([, z]) => z + 1 === s) || b.filled.some(([, z]) => z + 1 === s)) classification = 'GAP'
  const persisted = received + 2 + Math.round(rnd(n.idx, s, 4) * 7)
  return {
    node: n, boot: b, seq: s, t, deviceUtc, timeSource, received, persisted, delivery, classification,
    uncertaintyMs: timeSource === 'NTP' ? 8 : timeSource === 'ESTIMATED' ? 120 + s * 9 : null,
  }
}

// ---------- valores ----------
export function fieldValue(n: NodeSpec, b: BootSpec, s: number, f: FieldSpec, fi: number, t: number, variant = 0): number | null {
  if (inRanges(s, b.nulls) && fi === 0) return null
  const day = (2 * Math.PI * (t % (24 * H))) / (24 * H)
  const slow = Math.sin(day + n.idx * 0.9 + fi) * f.amp
  const fast = Math.sin((2 * Math.PI * (t % (37 * MIN))) / (37 * MIN) + fi) * f.amp * 0.08
  const noise = (rnd(n.idx, b.boot_counter, s, 10 + fi, variant) - 0.5) * 2 * f.noise
  const v = f.base + slow + fast + noise + (variant ? f.amp * 0.31 : 0)
  return Number(v.toFixed(f.digits))
}

function setPath(obj: Record<string, unknown>, path: string, value: unknown) {
  const parts = path.split('.')
  let cur: Record<string, unknown> = obj
  parts.forEach((p, i) => {
    if (i === parts.length - 1) cur[p] = value
    else cur = cur[p] as Record<string, unknown>
  })
}

export function dataFor(o: ObsRec, variant = 0): Record<string, unknown> {
  const fs = fieldsByType[o.node.device_type_id] ?? []
  const vals = fs.map((f, i) => fieldValue(o.node, o.boot, o.seq, f, i, o.t, variant))
  if (o.node.device_type_id === 'enose-v2') {
    const d: Record<string, unknown> = {
      adc: { device: 'ADS1115', channels: [{ channel: 0, valid: true, raw: 0, voltage_v: 0 }, { channel: 1, valid: true, raw: 0, voltage_v: 0 }] },
      mq: [{ name: 'MQ-135', channel: 0, vout_v: 0, rs_ohms: 0 }, { name: 'MQ-3', channel: 1, vout_v: 0, rs_ohms: 0 }],
      environment: { temperature_c: 0, relative_humidity_pct: 0 },
    }
    fs.forEach((f, i) => setPath(d, f.path, vals[i]))
    const ch = (d.adc as { channels: { raw: number; voltage_v: number }[] }).channels
    ch[0]!.raw = Math.round((ch[0]!.voltage_v / 4.096) * 32767)
    ch[1]!.voltage_v = Number((1.1 + (vals[3] ?? 0) / 20000).toFixed(4))
    ch[1]!.raw = Math.round((ch[1]!.voltage_v / 4.096) * 32767)
    const mq = d.mq as { vout_v: number; rs_ohms: number }[]
    mq[0]!.vout_v = ch[0]!.voltage_v
    mq[1]!.vout_v = ch[1]!.voltage_v
    return d
  }
  const d: Record<string, unknown> = {}
  fs.forEach((f, i) => (d[f.path] = vals[i]))
  d.sensor_status = vals[0] === null ? 'READ_ERROR' : 'OK'
  return d
}

// ---------- payload crudo, tal como lo escribiría el firmware ----------
const iso = (t: number) => new Date(t).toISOString()

export function envelopeFor(o: ObsRec, opts: { attempt?: number; variant?: number } = {}): string {
  const b = o.boot
  const time =
    o.timeSource === 'NONE'
      ? `{"source":"NONE","device_utc":null,"uptime_ms":${o.t - b.start + 2311}}`
      : o.timeSource === 'ESTIMATED'
        ? `{"source":"ESTIMATED","device_utc":"${iso(o.deviceUtc!)}","uptime_ms":${o.t - b.start + 2311},"last_sync_utc":null,"uncertainty_ms":${o.uncertaintyMs}}`
        : `{"source":"NTP","device_utc":"${iso(o.deviceUtc!)}","uptime_ms":${o.t - b.start + 2311},"last_sync_utc":"${iso(b.start + 14_000)}","uncertainty_ms":8}`
  // El firmware escribe JSON compacto con este orden de claves; se guarda y se muestra tal cual.
  return (
    `{"schema_version":"1.0","message_type":"telemetry",` +
    `"device_type":{"id":"${o.node.device_type_id}","version":${o.node.device_type_version}},` +
    `"node":{"id":"${o.node.node_id}","boot_counter":${b.boot_counter},"firmware":"${b.firmware}","reset_reason":"${b.reset_reason}"},` +
    `"sampling":{"sample_sequence":${o.seq},"period_ms":${o.node.period_ms}},` +
    `"time":${time},` +
    `"delivery":{"type":"${o.delivery}","attempt":${opts.attempt ?? 1}},` +
    `"data":${JSON.stringify(dataFor(o, opts.variant ?? 0))}}`
  )
}

// ---------- rechazos simulados ----------
export type RejectSpec = {
  id: number
  node: NodeSpec | null
  topicNode: string
  tenant: string
  received: number
  code: 'INVALID_JSON' | 'INVALID_UTF8' | 'DATA_SCHEMA_INVALID' | 'UNKNOWN_NODE' | 'TOPIC_NODE_MISMATCH' | 'DUPLICATE_KEYS'
  detail: Record<string, unknown>
  payload: Uint8Array
  boot?: number
  seq?: number
}

const te = new TextEncoder()
export const rejects: RejectSpec[] = (() => {
  const out: RejectSpec[] = []
  const n0 = nodes[0]!, n2 = nodes[2]!, n7 = nodes[7]!
  let k = 0
  const add = (r: Omit<RejectSpec, 'id'>) => out.push({ ...r, id: 9_000_000_000_000 + ++k })
  add({
    node: n0, topicNode: n0.node_id, tenant: 'lab-a', received: ago(3.1) + 412, code: 'DATA_SCHEMA_INVALID',
    detail: { path: '/data/relative_humidity_pct', message: '104.2 es mayor que el máximo 100', schema: 'generic-env v1' },
    payload: te.encode(`{"schema_version":"1.0","message_type":"telemetry","device_type":{"id":"generic-env","version":1},"node":{"id":"lab-a-env-001","boot_counter":12,"firmware":"1.4.1","reset_reason":"BROWNOUT"},"sampling":{"sample_sequence":9911,"period_ms":10000},"time":{"source":"NTP","device_utc":"${iso(ago(3.1))}","uptime_ms":101090311,"last_sync_utc":"${iso(ago(31.4))}","uncertainty_ms":8},"delivery":{"type":"LIVE","attempt":1},"data":{"temperature_c":21.93,"relative_humidity_pct":104.2,"pressure_pa":100871,"sensor_status":"OK"}}`),
    boot: 12, seq: 9911,
  })
  add({
    node: n2, topicNode: n2.node_id, tenant: 'lab-a', received: ago(9.02), code: 'INVALID_JSON',
    detail: { position: 211, message: 'Fin inesperado de la entrada' },
    payload: te.encode(`{"schema_version":"1.0","message_type":"telemetry","device_type":{"id":"enose-v2","version":1},"node":{"id":"enose-01","boot_counter":43,"firmware":"2.3.1","reset_reason":"BROWNOUT"},"sampling":{"sample_sequence":2,"period_ms":5000},"time":{"sou`),
  })
  const bad = te.encode(`{"schema_version":"1.0","message_type":"telemetry","device_type":{"id":"enose-v2","version":1},"node":{"id":"enose-01","boot_counter":43},"data":{"note":"cal`)
  const withFF = new Uint8Array(bad.length + 4)
  withFF.set(bad)
  withFF.set([0xff, 0xfe, 0x22, 0x7d], bad.length)
  add({
    node: n2, topicNode: n2.node_id, tenant: 'lab-a', received: ago(9.01), code: 'INVALID_UTF8',
    detail: { byte_offset: bad.length, message: 'Byte 0xFF no válido en UTF-8' }, payload: withFF,
  })
  add({
    node: null, topicNode: 'lab-a-env-009', tenant: 'lab-a', received: ago(14.5), code: 'UNKNOWN_NODE',
    detail: { topic_node_id: 'lab-a-env-009', message: 'Nodo no registrado' },
    payload: te.encode(`{"schema_version":"1.0","message_type":"telemetry","device_type":{"id":"generic-env","version":1},"node":{"id":"lab-a-env-009","boot_counter":1},"sampling":{"sample_sequence":0,"period_ms":10000},"time":{"source":"NONE","device_utc":null,"uptime_ms":4100},"delivery":{"type":"LIVE","attempt":1},"data":{"temperature_c":22.1}}`),
  })
  add({
    node: n7, topicNode: n7.node_id, tenant: 'campo-norte', received: ago(20.3), code: 'DUPLICATE_KEYS',
    detail: { path: '/data', key: 'temperature_c', message: 'Clave repetida en el mismo objeto' },
    payload: te.encode(`{"schema_version":"1.0","message_type":"telemetry","device_type":{"id":"generic-env","version":1},"node":{"id":"cn-met-01","boot_counter":3},"sampling":{"sample_sequence":1610,"period_ms":60000},"time":{"source":"NTP","device_utc":"${iso(ago(20.3))}"},"delivery":{"type":"LIVE","attempt":1},"data":{"temperature_c":14.2,"temperature_c":14.9}}`),
    boot: 3, seq: 1610,
  })
  return out
})()

export function rawTopic(tenant: string, node: string) {
  return `iot/v1/${tenant}/${node}/telemetry`
}
