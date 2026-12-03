import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { analysis, type Chart, type DashboardItem } from '../api/analysis'
import { ApiError } from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import { ChartView, type Selected } from '../components/ChartView'
import { Empty, ErrorState, Notice, SkeletonBlock } from '../components/States'
import { SelectedObservation } from './ChartBuilderPage'
import '../styles/analysis.css'

/** /tableros/nuevo y /tableros/:dashboardId: varias gráficas guardadas en una vista. */
export function DashboardPage() {
  const { dashboardId } = useParams()
  const { tenant } = useAuth()
  const nav = useNavigate()
  const qc = useQueryClient()
  const dash = useQuery({ queryKey: ['dashboard', dashboardId], queryFn: () => analysis.dashboard(dashboardId!), enabled: !!dashboardId })
  const charts = useQuery({ queryKey: ['charts', tenant?.tenant_id], queryFn: () => analysis.charts(tenant!.tenant_id), enabled: !!tenant })
  const [editing, setEditing] = useState(!dashboardId)
  const [name, setName] = useState('')
  const [visibility, setVisibility] = useState<'private' | 'tenant'>('private')
  const [layout, setLayout] = useState<DashboardItem[]>([])
  const [selected, setSelected] = useState<Selected | null>(null)
  useEffect(() => {
    if (dash.data) {
      setName(dash.data.name)
      setVisibility(dash.data.visibility)
      setLayout(dash.data.layout)
    }
  }, [dash.data])
  const save = useMutation({
    mutationFn: () => {
      const body = { name: name.trim() || 'Tablero sin nombre', visibility, layout, description: null }
      return dash.data ? analysis.updateDashboard(dash.data.dashboard_id, { ...body, revision: dash.data.revision }) : analysis.createDashboard(tenant!.tenant_id, body)
    },
    onSuccess: (d) => {
      qc.setQueryData(['dashboard', d.dashboard_id], d)
      void qc.invalidateQueries({ queryKey: ['dashboards'] })
      setEditing(false)
      nav(`/tableros/${d.dashboard_id}`, { replace: true })
    },
  })
  const archive = useMutation({
    mutationFn: () => analysis.archiveDashboard(dash.data!.dashboard_id, dash.data!.revision),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['dashboards'] })
      nav('/graficas')
    },
  })

  if (dashboardId && dash.isLoading) return <div className="page"><SkeletonBlock height={420} /></div>
  if (dashboardId && dash.isError) return <div className="page"><ErrorState error={dash.error} retry={() => void dash.refetch()} /></div>
  const byId = new Map<string, Chart>([...(charts.data ?? []), ...(dash.data?.charts ?? [])].map((c) => [c.chart_id, c]))
  const shown = (editing ? layout : dash.data?.layout ?? []).map((i) => ({ item: i, chart: byId.get(i.chart_id) })).filter((x) => x.chart)

  return (
    <div className="page">
      <p><Link className="link small" to="/graficas">Gráficas</Link></p>
      <div className="page-head" style={{ marginTop: 8, marginBottom: 18 }}>
        <div>
          <h1>{dash.data?.name ?? 'Nuevo tablero'}</h1>
          {dash.data && <p>De <span className="m ink-2">{dash.data.created_by_email}</span>, {dash.data.visibility === 'tenant' ? 'compartido con el tenant' : 'privado'}. Cada gráfica lee la evidencia al abrirse.</p>}
        </div>
        {dash.data?.can_edit && !editing && <button className="btn" onClick={() => setEditing(true)}>Editar tablero</button>}
      </div>
      {dash.data && dash.data.hidden_charts > 0 && <div style={{ marginBottom: 16 }}><Notice>{dash.data.hidden_charts === 1 ? 'Una gráfica de este tablero no se muestra' : `${dash.data.hidden_charts} gráficas de este tablero no se muestran`}: son privadas de otra persona o se archivaron.</Notice></div>}

      {editing && (
        <section className="panel" style={{ marginBottom: 20 }} aria-labelledby="edit-h">
          <div className="panel-head"><h2 id="edit-h">Composición</h2></div>
          <form className="panel-body stack" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
            <div className="form-grid">
              <div className="field"><label htmlFor="d-name">Nombre</label><input id="d-name" className="input" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="Sala limpia, turno de noche" /></div>
              <div className="field"><label htmlFor="d-vis">Quién lo ve</label><select id="d-vis" className="select" value={visibility} onChange={(e) => setVisibility(e.target.value as 'private' | 'tenant')}><option value="private">Solo yo</option><option value="tenant">Todo el tenant</option></select></div>
            </div>
            <div className="field">
              <span className="label">Gráficas</span>
              {!charts.data?.length ? <p className="small muted">No hay gráficas guardadas. <Link className="link" to="/graficas/nueva">Crea una</Link> y vuelve.</p> : (
                <div className="node-pick">
                  {charts.data.map((c) => {
                    const at = layout.findIndex((i) => i.chart_id === c.chart_id)
                    return (
                      <label key={c.chart_id}>
                        <input type="checkbox" checked={at >= 0} onChange={(e) => setLayout(e.target.checked ? [...layout, { chart_id: c.chart_id, width: 'half' }] : layout.filter((i) => i.chart_id !== c.chart_id))} />
                        <span style={{ flex: 1 }}>{c.name}</span>
                        {at >= 0 && (
                          <select className="select" style={{ width: 'auto', minHeight: 28 }} aria-label={`Ancho de ${c.name}`} value={layout[at]!.width} onChange={(e) => setLayout(layout.map((i, j) => (j === at ? { ...i, width: e.target.value as 'full' | 'half' } : i)))}>
                            <option value="half">Media fila</option><option value="full">Fila completa</option>
                          </select>
                        )}
                      </label>
                    )
                  })}
                </div>
              )}
            </div>
            {save.isError && <p className="small bad">{save.error instanceof ApiError && save.error.status === 409 ? 'Otra persona cambió el tablero. Recarga para ver su versión.' : (save.error as Error).message}</p>}
            <div className="flex flex-wrap gap-2">
              <button className="btn btn--primary" type="submit" disabled={save.isPending}>{save.isPending ? 'Guardando…' : 'Guardar tablero'}</button>
              {dash.data && <button className="btn btn--quiet" type="button" onClick={() => { setEditing(false); setLayout(dash.data!.layout) }}>Cancelar</button>}
              {dash.data?.can_edit && <button className="btn btn--quiet" type="button" onClick={() => archive.mutate()}>Archivar</button>}
            </div>
          </form>
        </section>
      )}

      {shown.length === 0 ? (
        <Empty title="Tablero vacío">{editing ? 'Marca las gráficas que quieres ver juntas.' : 'Edita el tablero para añadir gráficas.'}</Empty>
      ) : (
        <div className="dash-grid">
          {shown.map(({ item, chart }) => (
            <section key={item.chart_id} className={`panel${item.width === 'full' ? ' w-full' : ''}`}>
              <div className="panel-head">
                <h2><Link className="link" to={`/graficas/${chart!.chart_id}`}>{chart!.name}</Link></h2>
                <Link className="btn btn--sm btn--quiet" to={`/graficas/${chart!.chart_id}`} aria-label={`Abrir ${chart!.name}`}>Abrir</Link>
              </div>
              <div className="panel-body"><ChartView spec={chart!.spec} compact onSelect={setSelected} /></div>
            </section>
          ))}
        </div>
      )}
      {selected && <div style={{ marginTop: 20 }}><SelectedObservation sel={selected} onClose={() => setSelected(null)} /></div>}
    </div>
  )
}
