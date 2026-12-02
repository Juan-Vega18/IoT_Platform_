import { describe, expect, it } from 'vitest'
import { base64ToBytes, bytesToBase64, hexDump, sha256Hex, strictUtf8 } from '../lib/bytes'
import { ApiError, buildUrl } from '../api/client'
import { known, classificationLabel } from '../lib/labels'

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

describe('cliente de la API', () => {
  it('omite vacíos y repite las listas como espera FastAPI', () => {
    const url = buildUrl('/nodes/n-1/observations', { boot_counter: 0, cursor: undefined, node: '', time_quality: ['SYNCED', 'UNSYNCED'] })
    expect(url).toBe('/api/v1/nodes/n-1/observations?boot_counter=0&time_quality=SYNCED&time_quality=UNSYNCED')
  })
  it('expone los errores por campo de problem+json', () => {
    const e = new ApiError({ type: 'about:blank', title: 'x', status: 422, errors: [{ field: 'node_id', message: 'mal' }] })
    expect(e.fieldErrors()).toEqual({ node_id: 'mal' })
  })
  it('un código desconocido no se confunde con uno conocido', () => {
    expect(known(classificationLabel, 'GAP')).toBe(true)
    expect(known(classificationLabel, 'toString')).toBe(false)
    expect(known(classificationLabel, null)).toBe(false)
  })
})
