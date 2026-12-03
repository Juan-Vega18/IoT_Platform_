import type { Condition, QueryRequest } from '../api/analysis'

const list = (s: string | null) => (s ? s.split(',').filter(Boolean) : [])

/** Lee la consulta de la URL (fuente de verdad: se comparte y se recarga tal cual). */
export function requestFromParams(sp: URLSearchParams): QueryRequest | null {
  const nodes = list(sp.get('nodos'))
  if (!nodes.length) return null
  let conditions: Condition[] = []
  try {
    conditions = JSON.parse(sp.get('cond') ?? '[]') as Condition[]
  } catch {
    conditions = []
  }
  const flag = (k: string) => (sp.get(k) === 'si' ? true : sp.get(k) === 'no' ? false : null)
  return {
    node_ids: nodes,
    fields: list(sp.get('campos')),
    time_basis: sp.get('reloj') === 'device' ? 'device' : 'server',
    from: sp.get('desde'),
    to: sp.get('hasta'),
    boot_counter: sp.get('arranque') ? Number(sp.get('arranque')) : null,
    classifications: list(sp.get('clases')) as QueryRequest['classifications'],
    time_quality: list(sp.get('calidad')) as QueryRequest['time_quality'],
    delivery_type: sp.get('entrega') === 'LIVE' || sp.get('entrega') === 'BACKLOG' ? (sp.get('entrega') as 'LIVE' | 'BACKLOG') : null,
    with_duplicates: flag('dup'),
    with_conflicts: flag('conf'),
    conditions,
    order: sp.get('orden') === 'asc' ? 'asc' : 'desc',
  }
}

