import { API_BASE_URL } from './config'
import type { Problem } from './types'

/** Error de la API normalizado. Acepta problem+json (RFC 9457) y el {"detail": ...} de FastAPI. */
export class ApiError extends Error {
  readonly status: number
  readonly problem: Problem
  constructor(problem: Problem) {
    super(problem.detail ?? problem.title)
    this.status = problem.status
    this.problem = problem
  }
  fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {}
    for (const e of this.problem.errors ?? []) if (e.field !== undefined) out[e.field] = e.message ?? ''
    return out
  }
}

type Tokens = { access: string; refresh?: string | null }
let tokens: Tokens | null = null
let onUnauthorized: (() => void) | null = null
let refreshing: Promise<boolean> | null = null

export function setTokens(t: Tokens | null) {
  tokens = t
}
export function getTokens() {
  return tokens
}
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn
}

async function toProblem(res: Response): Promise<Problem> {
  const fallback: Problem = { type: 'about:blank', title: res.statusText || 'Error de la API', status: res.status }
  let body: unknown
  try {
    body = await res.json()
  } catch {
    return fallback
  }
  if (body && typeof body === 'object') {
    const b = body as Record<string, unknown>
    if (typeof b.title === 'string') return { ...fallback, ...(b as Problem), status: res.status }
    // FastAPI: {"detail": "texto"} o {"detail": [{loc, msg}]}
    if (typeof b.detail === 'string') return { ...fallback, detail: b.detail }
    if (Array.isArray(b.detail)) {
      const errors = b.detail.map((d: { loc?: unknown[]; msg?: string }) => ({
        field: (d.loc ?? []).filter((x) => x !== 'body').join('.'),
        message: d.msg ?? 'Valor no válido',
      }))
      return { ...fallback, title: 'Datos no válidos', errors }
    }
  }
  return fallback
}

type Scalar = string | number | boolean | null | undefined
export type Query = { [k: string]: Scalar | readonly Scalar[] }

export function buildUrl(path: string, query?: Query): string {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(query ?? {})) {
    // Las listas se repiten (?k=a&k=b), como las espera FastAPI.
    for (const item of Array.isArray(v) ? v : [v]) {
      if (item === undefined || item === null || item === '') continue
      qs.append(k, String(item))
    }
  }
  const s = qs.toString()
  return `${API_BASE_URL}${path}${s ? `?${s}` : ''}`
}

async function tryRefresh(): Promise<boolean> {
  if (!tokens?.refresh) return false
  refreshing ??= (async () => {
    try {
      const res = await fetch(buildUrl('/auth/refresh'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: tokens?.refresh }),
      })
      if (!res.ok) return false
      const s = (await res.json()) as { access_token: string; refresh_token?: string }
      tokens = { access: s.access_token, refresh: s.refresh_token ?? tokens?.refresh }
      window.dispatchEvent(new CustomEvent('api:tokens', { detail: tokens }))
      return true
    } catch {
      return false
    } finally {
      queueMicrotask(() => (refreshing = null))
    }
  })()
  return refreshing
}

export async function request(
  method: string,
  path: string,
  opts: { query?: Query; body?: unknown; raw?: boolean; signal?: AbortSignal } = {},
  retried = false,
): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json, application/problem+json' }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  if (tokens?.access) headers.Authorization = `Bearer ${tokens.access}`
  const res = await fetch(buildUrl(path, opts.query), {
    method,
    headers,
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    signal: opts.signal,
  })
  if (res.status === 401 && !retried && path !== '/auth/login' && path !== '/auth/refresh') {
    if (await tryRefresh()) return request(method, path, opts, true)
    onUnauthorized?.()
  }
  if (!res.ok) throw new ApiError(await toProblem(res))
  return res
}

export async function getJson<T>(path: string, query?: Query, signal?: AbortSignal): Promise<T> {
  const res = await request('GET', path, { query, signal })
  return (await res.json()) as T
}
export async function sendJson<T>(method: 'POST' | 'PATCH', path: string, body?: unknown): Promise<T> {
  const res = await request(method, path, { body })
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}
