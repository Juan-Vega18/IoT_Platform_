import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { analysis, type ChartSpec } from '../api/analysis'
import { useAuth } from '../auth/AuthProvider'
import { Icon } from '../components/Icon'
import { Empty, ErrorState, SkeletonRows } from '../components/States'
import { ago } from '../lib/format'
import '../styles/analysis.css'

const kindLabel: Record<ChartSpec['kind'], string> = { time: 'En el tiempo', xy: 'Y frente a X', live: 'En vivo' }

function summary(spec: ChartSpec): string {
  const nodes = new Set(spec.series.map((s) => s.node_id))
  const fields = [...new Set(spec.series.map((s) => s.field))]
  if (spec.series.length === 1) return `${spec.series[0]!.node_id}·${spec.series[0]!.field}`
  return `${fields.join(', ')} · ${nodes.size === 1 ? [...nodes][0] : `${nodes.size} nodos`}`
}

/** /graficas: gráficas y tableros guardados del tenant. */
export function ChartsPage() {
  const { tenant } = useAuth()
  const t = tenant?.tenant_id ?? ''
  const charts = useQuery({ queryKey: ['charts', t], queryFn: () => analysis.charts(t), enabled: !!t })
  const dashes = useQuery({ queryKey: ['dashboards', t], queryFn: () => analysis.dashboards(t), enabled: !!t })
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Gráficas</h1>
          <p>Gráficas propias y compartidas en {tenant?.name ?? 'el tenant'}. Una gráfica guarda qué dibujar, nunca los valores: al abrirla se leen de la evidencia, con su identidad.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link className="btn btn--primary" to="/graficas/nueva"><Icon name="plus" />Nueva gráfica</Link>
          <Link className="btn" to="/tableros/nuevo">Nuevo tablero</Link>
        </div>
      </div>

      <section className="stack" aria-labelledby="dash-h" style={{ marginTop: 8 }}>
        <h2 id="dash-h">Tableros</h2>
        {dashes.isLoading ? <SkeletonRows rows={2} cols={4} /> : dashes.isError ? <ErrorState error={dashes.error} retry={() => void dashes.refetch()} /> : !dashes.data?.length ? (
          <Empty title="Sin tableros">Un tablero reúne varias gráficas guardadas en una sola vista.</Empty>
        ) : (
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>Nombre</th><th>Gráficas</th><th>Quién lo ve</th><th>Autor</th><th>Cambiado</th></tr></thead>
              <tbody>
                {dashes.data.map((d) => (
                  <tr key={d.dashboard_id}>
                    <td data-label="Nombre"><Link className="link" to={`/tableros/${d.dashboard_id}`}>{d.name}</Link></td>
                    <td data-label="Gráficas" className="m">{d.layout.length}</td>
                    <td data-label="Quién lo ve">{d.visibility === 'tenant' ? <span className="chip chip--cool">Tenant</span> : <span className="chip chip--muted">Solo yo</span>}</td>
                    <td data-label="Autor" className="m small">{d.created_by_email}</td>
                    <td data-label="Cambiado" className="small muted">{ago(d.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="stack" aria-labelledby="charts-h" style={{ marginTop: 32 }}>
        <h2 id="charts-h">Gráficas guardadas</h2>
        {charts.isLoading ? <SkeletonRows rows={4} cols={5} /> : charts.isError ? <ErrorState error={charts.error} retry={() => void charts.refetch()} /> : !charts.data?.length ? (
          <Empty title="Aún no hay gráficas guardadas" action={<Link className="btn btn--primary" to="/graficas/nueva"><Icon name="plus" />Crear la primera</Link>}>
            Elige uno o varios nodos y campos, el eje (tiempo del servidor, del dispositivo u otro campo) y el rango. Puedes superponer el mismo campo de varios nodos.
          </Empty>
        ) : (
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>Nombre</th><th>Tipo</th><th>Series</th><th>Quién la ve</th><th>Autor</th><th>Cambiada</th></tr></thead>
              <tbody>
                {charts.data.map((c) => (
                  <tr key={c.chart_id}>
                    <td data-label="Nombre"><Link className="link" to={`/graficas/${c.chart_id}`}>{c.name}</Link></td>
                    <td data-label="Tipo">{kindLabel[c.spec.kind]}</td>
                    <td data-label="Series" className="m small">{summary(c.spec)}{c.spec.kind === 'xy' && c.spec.x_field ? ` vs ${c.spec.x_field}` : ''}</td>
                    <td data-label="Quién la ve">{c.visibility === 'tenant' ? <span className="chip chip--cool">Tenant</span> : <span className="chip chip--muted">Solo yo</span>}</td>
                    <td data-label="Autor" className="m small">{c.created_by_email}</td>
                    <td data-label="Cambiada" className="small muted">{ago(c.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
