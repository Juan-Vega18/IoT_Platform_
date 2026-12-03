import { describe, expect, it } from 'vitest'
import { parseSse } from '../api/analysis'
import { SequenceTracker, crossed, decodeSpec, defaultSpec, encodeSpec, groupByUnit, movingAverage, resolveRange, rollingStats, suggestWindow } from '../lib/chartSpec'
import { niceTicks } from '../lib/chartSpec'
import { requestFromParams } from '../lib/queryParams'

describe('especificación de gráfica', () => {
  it('ida y vuelta por la URL sin perder nada (también con tildes)', () => {
    const spec = { ...defaultSpec([{ node_id: 'sim-env-01', field: 'temperature_c', label: 'Temperatura sala ñ' }]), kind: 'xy' as const, x_field: 'relative_humidity_pct' }
    expect(decodeSpec(encodeSpec(spec))).toEqual(spec)
    expect(decodeSpec('no-es-base64-json')).toBeNull()
  })
  it('rango relativo anclado al minuto; absoluto tal cual', () => {
    const now = Date.parse('2026-12-02T10:00:30Z')
    const r = resolveRange({ ...defaultSpec(), range: { mode: 'relative', last_seconds: 3600 } }, now)
    expect(new Date(r.to).toISOString()).toBe('2026-12-02T10:01:00.000Z')
    expect(r.to - r.from).toBe(3_600_000)
    const a = resolveRange({ ...defaultSpec(), range: { mode: 'absolute', from: '2026-12-01T00:00:00Z', to: '2026-12-02T00:00:00Z' } })
    expect(a.to - a.from).toBe(86_400_000)
  })
  it('nunca dos unidades en un eje', () => {
    const g = groupByUnit([{ unit: '°C', k: 1 }, { unit: '%', k: 2 }, { unit: '°C', k: 3 }, { unit: null, k: 4 }])
    expect(g.map((x) => [x.unit, x.items.map((i) => i.k)])).toEqual([['°C', [1, 3]], ['%', [2]], [null, [4]]])
  })
  it('ventana sugerida ~300 ventanas por rango', () => {
    expect(suggestWindow(3_600_000)).toBe(60)
    expect(suggestWindow(86_400_000)).toBe(300)
  })
})

describe('estadísticas en vivo', () => {
  it('móviles sobre los últimos N números, sin contar null', () => {
    const s = rollingStats([1, null, 2, 3, null, 4], 3)
    expect(s.n).toBe(3)
    expect(s.mean).toBe(3)
    expect(s.min).toBe(2)
    expect(s.max).toBe(4)
    expect(s.last).toBe(4)
    expect(s.std).toBeCloseTo(1)
    expect(rollingStats([null], 5)).toMatchObject({ n: 0, mean: null })
  })
  it('media móvil solo cuando hay N valores', () => {
    expect(movingAverage([2, 4, 6, null, 8], 2)).toEqual([null, 3, 5, 5, 7])
  })
  it('umbrales superior e inferior', () => {
    const t = [{ value: 30, label: 'alto', kind: 'upper' as const }, { value: 10, label: 'bajo', kind: 'lower' as const }]
    expect(crossed(31, t).map((x) => x.label)).toEqual(['alto'])
    expect(crossed(9, t).map((x) => x.label)).toEqual(['bajo'])
    expect(crossed(30, t)).toEqual([])
    expect(crossed(null, t)).toEqual([])
  })
  it('huecos, fuera de orden y arranques por nodo', () => {
    const tr = new SequenceTracker()
    expect(tr.observe('n', 1, 0)).toEqual({ missing: 0, outOfOrder: false, newBoot: false })
    expect(tr.observe('n', 1, 4).missing).toBe(3)
    expect(tr.observe('n', 1, 2).outOfOrder).toBe(true)
    expect(tr.observe('n', 2, 0).newBoot).toBe(true)
    expect(tr.observe('m', 1, 9).newBoot).toBe(false)
  })
  it('SSE: eventos completos y resto pendiente', () => {
    const { events, rest } = parseSse('event: hello\ndata: {"node_id":"a"}\n\n: latido\n\nevent: observation\nid: 1\ndata: {"observation_id":1,"values":{}}\n\nevent: obs')
    expect(events.map((e) => e.type)).toEqual(['hello', 'observation'])
    expect(rest).toBe('event: obs')
  })
})

describe('explorador y dispersión', () => {
  it('la consulta vive en la URL', () => {
    const r = requestFromParams(new URLSearchParams('nodos=a-001,b-002&campos=t_c&clases=GAP&dup=si&cond=%5B%7B%22field%22%3A%22t_c%22%2C%22op%22%3A%22gt%22%2C%22value%22%3A3%7D%5D'))!
    expect(r.node_ids).toEqual(['a-001', 'b-002'])
    expect(r.classifications).toEqual(['GAP'])
    expect(r.with_duplicates).toBe(true)
    expect(r.with_conflicts).toBeNull()
    expect(r.conditions).toEqual([{ field: 't_c', op: 'gt', value: 3 }])
    expect(requestFromParams(new URLSearchParams(''))).toBeNull()
  })
  it('marcas de eje redondas', () => {
    expect(niceTicks(0, 10)).toEqual([0, 2, 4, 6, 8, 10])
    expect(niceTicks(-0.3, 0.3, 6)).toEqual([-0.3, -0.2, -0.1, 0, 0.1, 0.2, 0.3])
  })
})
