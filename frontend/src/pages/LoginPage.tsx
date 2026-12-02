import { useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { ApiError } from '../api/client'
import { DEMO_LOGIN } from '../api/config'
import { useAuth } from '../auth/AuthProvider'
import { Identity } from '../components/Bits'
import { Mark } from '../components/Icon'
import { ThemeToggle } from '../components/Shell'
import { Notice } from '../components/States'
import example from '../../../docs/contracts/v1/examples/valid-backlog-reloj-estimado.json'

export function LoginPage() {
  const { user, login, expired } = useAuth()
  const nav = useNavigate()
  const loc = useLocation() as { state?: { from?: string } }
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (user) return <Navigate to={loc.state?.from ?? '/nodos'} replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await login(email.trim(), password)
      nav(loc.state?.from ?? '/nodos', { replace: true })
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.status === 429
            ? 'Demasiados intentos. Espera un minuto antes de volver a probar.'
            : err.problem.detail ?? err.problem.title
          : 'No hay conexión con la API. Revisa que esté en marcha.',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <section className="login-form">
        <div className="flex items-center justify-between" style={{ maxWidth: 380 }}>
          <span className="wordmark"><Mark />IoT Platform</span>
          <ThemeToggle />
        </div>
        <div>
          <h1>Iniciar sesión</h1>
          <p className="muted" style={{ marginTop: 8 }}>Nodos, series e integridad de tu laboratorio.</p>
        </div>
        {expired && <Notice tone="warn">Tu sesión caducó. Vuelve a iniciarla para continuar donde estabas.</Notice>}
        <form onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="email">Correo</label>
            <input id="email" className="input" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={!!error} />
          </div>
          <div className="field">
            <label htmlFor="password">Contraseña</label>
            <input id="password" className="input" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={!!error} aria-describedby={error ? 'login-err' : undefined} />
          </div>
          {error && <p id="login-err" className="err small bad" role="alert">{error}</p>}
          <button className="btn btn--primary" type="submit" disabled={busy || !email || !password}>
            {busy ? 'Comprobando…' : 'Iniciar sesión'}
          </button>
          {DEMO_LOGIN && (
            <p className="muted small">
              Cuenta de demostración: <code className="m ink-2">{DEMO_LOGIN.split(' ')[0]}</code> con la contraseña <code className="m ink-2">{DEMO_LOGIN.split(' ').slice(1).join(' ')}</code>.
            </p>
          )}
        </form>
      </section>
      <aside className="login-side" aria-label="Cómo registra los datos la plataforma">
        <h2>Cada dato tiene identidad</h2>
        <p className="muted" style={{ maxWidth: '46ch' }}>
          Una observación es única por nodo, arranque y secuencia. Lo que falta, lo repetido y lo que llegó tarde queda registrado; nada se interpola.
        </p>
        <div className="panel" style={{ maxWidth: 560 }}>
          <div className="panel-body">
            <div className="reading">
              <Identity node={example.node.id} boot={example.node.boot_counter} seq={example.sampling.sample_sequence} />
            </div>
          </div>
          <dl className="kv panel-body" style={{ borderTop: '1px solid var(--color-rule)' }}>
            <dt>Reloj del dispositivo</dt>
            <dd><span className="m cool">{example.time.device_utc}</span> <span className="muted">estimado, ±{example.time.uncertainty_ms} ms</span></dd>
            <dt>Entrega</dt>
            <dd>{example.delivery.type === 'BACKLOG' ? 'Desde el respaldo del nodo' : 'En vivo'}, intento {example.delivery.attempt}</dd>
            <dt>Temperatura</dt>
            <dd><span className="m">null</span> <span className="muted">el sensor informó {example.data.sensor_status}</span></dd>
          </dl>
        </div>
        <p className="muted xs">Ejemplo válido del contrato v1 del mensaje (docs/contracts/v1).</p>
      </aside>
    </div>
  )
}
