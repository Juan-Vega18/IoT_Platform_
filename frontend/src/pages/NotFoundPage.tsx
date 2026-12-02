import { Link } from 'react-router-dom'

export function NotFoundPage() {
  return (
    <div className="page">
      <h1>Esta dirección no existe</h1>
      <p className="muted" style={{ marginTop: 8 }}>Puede que el enlace esté incompleto.</p>
      <p style={{ marginTop: 16 }}><Link className="link" to="/nodos">Ir a los nodos</Link></p>
    </div>
  )
}
