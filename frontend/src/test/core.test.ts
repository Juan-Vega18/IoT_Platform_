import { describe, expect, it } from 'vitest'
import { base64ToBytes, bytesToBase64, hexDump, sha256Hex, strictUtf8 } from '../lib/bytes'
import { downsample } from '../mocks/handlers'
import { ApiError } from '../api/client'
import { nodes, observation, lastSeq, isStored, envelopeFor } from '../mocks/data'
import type { Series } from '../api/types'

describe('bytes', () => {
  it('SHA-256 coincide con el vector conocido de "abc"', async () => {
    expect(await sha256Hex(new TextEncoder().encode('abc'))).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
  })
  it('base64 ida y vuelta conserva los bytes exactos, incluso inválidos en UTF-8', () => {
    const b = new Uint8Array([0x7b, 0xff, 0xfe, 0x00, 0x7d])
    expect(Array.from(base64ToBytes(bytesToBase64(b)))).toEqual(Array.from(b))
  })
  it('UTF-8 estricto no repara: devuelve null', () => {
    expect(strictUtf8(new Uint8Array([0x61, 0xff]))).toBeNull()
    expect(strictUtf8(new TextEncoder().encode('ñ'))).toBe('ñ')
  })
  it('volcado hexadecimal de 16 bytes por fila', () => {
    const rows = hexDump(new Uint8Array(20))
    expect(rows).toHaveLength(2)
    expect(rows[1]!.offset).toBe('00000010')
  })
})

describe('reducción de series', () => {
  const pts: Series['points'] = Array.from({ length: 10_000 }, (_, i) => [i, i === 5000 ? null : Math.sin(i / 50), 1, i, i])
  const out = downsample(pts, 1000)
  it('no supera el máximo y solo usa puntos reales', () => {
    expect(out.length).toBeLessThanOrEqual(1000 + 500)
    for (const p of out) expect(pts[p[3]]).toBe(p)
  })
  it('conserva los null (cortes) y el orden temporal', () => {
    expect(out.some((p) => p[1] === null)).toBe(true)
    for (let i = 1; i < out.length; i++) expect(out[i]![0]).toBeGreaterThan(out[i - 1]![0])
  })
  it('no toca series cortas', () => {
    expect(downsample(pts.slice(0, 10), 1000)).toHaveLength(10)
  })
})

describe('ApiError', () => {
  it('expone los errores por campo de problem+json', () => {
    const e = new ApiError({ title: 'x', status: 422, errors: [{ field: 'node_id', message: 'mal' }] })
    expect(e.fieldErrors()).toEqual({ node_id: 'mal' })
  })
})

describe('mock coherente con ADR-004', () => {
  it('las secuencias de un hueco no se guardan y la siguiente es GAP', () => {
    const n = nodes[0]!
    const b = n.boots[1]!
    const [a, z] = b.missing[0]!
    expect(isStored(b, a)).toBe(false)
    expect(isStored(b, z)).toBe(false)
    expect(observation(n, b, z + 1).classification).toBe('GAP')
  })
  it('el inicio de arranque con secuencia > 0 se clasifica GAP', () => {
    const n = nodes[2]!
    const b = n.boots[2]!
    expect(observation(n, b, b.firstSeq).classification).toBe('GAP')
  })
  it('lo rellenado llega como BACKLOG y OUT_OF_ORDER', () => {
    const n = nodes[0]!
    const b = n.boots[1]!
    const o = observation(n, b, b.filled[0]![0])
    expect(o.delivery).toBe('BACKLOG')
    expect(o.classification).toBe('OUT_OF_ORDER')
  })
  it('sin reloj del dispositivo, device_utc es null y el payload lo dice', () => {
    const n = nodes[4]!
    const b = n.boots[1]!
    const o = observation(n, b, 10)
    expect(o.deviceUtc).toBeNull()
    expect(JSON.parse(envelopeFor(o)).time.device_utc).toBeNull()
  })
  it('el payload simulado cumple las claves obligatorias del sobre', () => {
    const n = nodes[1]!
    const b = n.boots[0]!
    const env = JSON.parse(envelopeFor(observation(n, b, Math.min(5, lastSeq(b, n)))))
    for (const k of ['schema_version', 'message_type', 'device_type', 'node', 'sampling', 'time', 'delivery', 'data']) expect(env).toHaveProperty(k)
  })
})

import Ajv2020 from 'ajv/dist/2020'
import envelopeSchema from '../../../docs/contracts/v1/envelope.schema.json'
import { deviceTypes } from '../mocks/data'

describe('el mock respeta el contrato v1', () => {
  const ajv = new Ajv2020({ strict: false, allErrors: true })
  const env = ajv.compile(envelopeSchema)
  it.each(nodes.filter((n) => n.boots.length).map((n) => [n.node_id, n] as const))('payloads de %s válidos en sobre y data', (_id, n) => {
    const dt = deviceTypes.find((d) => d.device_type_id === n.device_type_id)!
    const data = ajv.compile(dt.data_schema)
    for (const b of n.boots) {
      for (const s of [b.firstSeq, b.firstSeq + 1, Math.min(lastSeq(b, n), b.firstSeq + 500)]) {
        if (!isStored(b, s)) continue
        const msg = JSON.parse(envelopeFor(observation(n, b, s)))
        expect(env(msg), JSON.stringify(env.errors)).toBe(true)
        expect(data(msg.data), JSON.stringify(data.errors)).toBe(true)
      }
    }
  })
})
