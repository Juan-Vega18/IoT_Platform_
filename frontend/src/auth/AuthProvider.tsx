import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '../api/endpoints'
import { setTokens, setUnauthorizedHandler } from '../api/client'
import type { Membership, User } from '../api/types'

type Stored = { access: string; refresh?: string | null; user: User; tenant: string }
type AuthCtx = {
  user: User | null
  tenant: Membership | null
  setTenant: (id: string) => void
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
  expired: boolean
}

const KEY = 'iot.session'
const Ctx = createContext<AuthCtx | null>(null)

// El token vive en sessionStorage: se pierde al cerrar la pestaña. El ADR de autenticación
// puede cambiarlo a cookie HttpOnly; este archivo es el único que habría que tocar.
function load(): Stored | null {
  try {
    const s = sessionStorage.getItem(KEY)
    return s ? (JSON.parse(s) as Stored) : null
  } catch {
    return null
  }
}
function save(s: Stored | null) {
  try {
    if (s) sessionStorage.setItem(KEY, JSON.stringify(s))
    else sessionStorage.removeItem(KEY)
  } catch {
    /* almacenamiento no disponible: la sesión dura lo que la página */
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient()
  const [state, setState] = useState<Stored | null>(() => {
    const s = load()
    if (s) setTokens({ access: s.access, refresh: s.refresh })
    return s
  })
  const [expired, setExpired] = useState(false)

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setTokens(null)
      save(null)
      setState(null)
      setExpired(true)
      qc.clear()
    })
    const onTokens = (e: Event) => {
      const t = (e as CustomEvent<{ access: string; refresh?: string | null }>).detail
      setState((s) => {
        const next = s ? { ...s, access: t.access, refresh: t.refresh } : s
        save(next)
        return next
      })
    }
    window.addEventListener('api:tokens', onTokens)
    return () => {
      setUnauthorizedHandler(null)
      window.removeEventListener('api:tokens', onTokens)
    }
  }, [qc])

  const login = useCallback(async (email: string, password: string) => {
    const s = await api.login(email, password)
    const tenant = s.user.memberships[0]?.tenant_id ?? ''
    const next: Stored = { access: s.access_token, refresh: s.refresh_token ?? null, user: s.user, tenant }
    setTokens({ access: next.access, refresh: next.refresh })
    save(next)
    setExpired(false)
    setState(next)
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.logout(state?.refresh)
    } catch {
      /* cerrar localmente aunque la API no responda */
    }
    setTokens(null)
    save(null)
    setState(null)
    qc.clear()
  }, [qc, state?.refresh])

  const setTenant = useCallback((id: string) => {
    setState((s) => {
      const next = s ? { ...s, tenant: id } : s
      save(next)
      return next
    })
  }, [])

  const value = useMemo<AuthCtx>(() => {
    const tenant = state?.user.memberships.find((m) => m.tenant_id === state.tenant) ?? state?.user.memberships[0] ?? null
    return { user: state?.user ?? null, tenant, setTenant, login, logout, expired }
  }, [state, setTenant, login, logout, expired])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  const c = useContext(Ctx)
  if (!c) throw new Error('useAuth fuera de AuthProvider')
  return c
}

export function useCanWrite() {
  const { tenant } = useAuth()
  return tenant?.role === 'owner' || tenant?.role === 'operator'
}
