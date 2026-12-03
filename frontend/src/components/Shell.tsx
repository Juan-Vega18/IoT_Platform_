import { useEffect, useState, type ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { DEMO_NOTICE } from '../api/config'
import { useAuth } from '../auth/AuthProvider'
import { Icon, Mark } from './Icon'

const links = [
  { to: '/nodos', label: 'Nodos' },
  { to: '/graficas', label: 'Gráficas' },
  { to: '/consultas', label: 'Consultas' },
  { to: '/en-vivo', label: 'En vivo' },
  { to: '/integridad', label: 'Integridad' },
  { to: '/evidencia', label: 'Evidencia cruda' },
  { to: '/tipos', label: 'Tipos de dispositivo' },
  { to: '/simulador', label: 'Simulador' },
]

type Theme = 'graphite' | 'paper'
function currentTheme(): Theme {
  const t = document.documentElement.dataset.theme
  if (t === 'paper' || t === 'graphite') return t
  return window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'paper' : 'graphite'
}

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(currentTheme)
  const next: Theme = theme === 'paper' ? 'graphite' : 'paper'
  return (
    <button
      type="button"
      className="btn btn--quiet btn--sm"
      aria-label={next === 'paper' ? 'Cambiar a fondo claro' : 'Cambiar a fondo grafito'}
      title={next === 'paper' ? 'Fondo claro' : 'Fondo grafito'}
      onClick={() => {
        document.documentElement.dataset.theme = next
        try {
          localStorage.setItem('theme', next)
        } catch {
          /* preferencia solo para esta visita */
        }
        setTheme(next)
      }}
    >
      <Icon name={next === 'paper' ? 'sun' : 'moon'} />
    </button>
  )
}

export function Shell({ children }: { children: ReactNode }) {
  const { user, tenant, setTenant, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const loc = useLocation()
  useEffect(() => setOpen(false), [loc.pathname])
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  return (
    <>
      <a className="skip" href="#main">Saltar al contenido</a>
      <header className="topbar">
        <div className="topbar-in">
          <NavLink to="/nodos" className="wordmark" aria-label="IoT Platform, inicio">
            <Mark />
            IoT Platform
          </NavLink>
          <nav className="nav" aria-label="Principal">
            {links.map((l) => (
              <NavLink key={l.to} to={l.to}>{l.label}</NavLink>
            ))}
          </nav>
          <div className="topbar-end">
            {user && user.memberships.length > 1 && (
              <label className="hide-sm">
                <span className="sr-only">Tenant</span>
                <select className="select" style={{ minHeight: 32, width: 'auto' }} value={tenant?.tenant_id} onChange={(e) => setTenant(e.target.value)}>
                  {user.memberships.map((m) => (
                    <option key={m.tenant_id} value={m.tenant_id}>{m.name}</option>
                  ))}
                </select>
              </label>
            )}
            <ThemeToggle />
            <button type="button" className="btn btn--quiet btn--sm hide-sm" onClick={() => void logout()} title={user?.email}>
              <Icon name="logout" />
              Salir
            </button>
            <button type="button" className="btn btn--sm menu-btn" aria-expanded={open} aria-controls="mobile-nav" onClick={() => setOpen((o) => !o)}>
              <Icon name={open ? 'close' : 'menu'} />
              Menú
            </button>
          </div>
        </div>
      </header>
      <div id="mobile-nav" className="mobile-nav" data-open={open}>
        <nav aria-label="Principal (móvil)">
          {links.map((l) => (
            <NavLink key={l.to} to={l.to}>{l.label}</NavLink>
          ))}
        </nav>
        {user && user.memberships.length > 1 && (
          <div className="field" style={{ marginTop: 24 }}>
            <label htmlFor="tenant-m">Tenant</label>
            <select id="tenant-m" className="select" value={tenant?.tenant_id} onChange={(e) => setTenant(e.target.value)}>
              {user.memberships.map((m) => (
                <option key={m.tenant_id} value={m.tenant_id}>{m.name} ({m.role})</option>
              ))}
            </select>
          </div>
        )}
        <p className="muted small" style={{ marginTop: 24 }}>{user?.email}</p>
        <button type="button" className="btn" style={{ marginTop: 12 }} onClick={() => void logout()}>
          <Icon name="logout" />
          Salir
        </button>
      </div>
      {DEMO_NOTICE && (
        <div className="mockbar" role="note">
          <div>
            <strong>Demostración.</strong>
            <span>{DEMO_NOTICE}</span>
          </div>
        </div>
      )}
      <main id="main" tabIndex={-1}>{children}</main>
    </>
  )
}
