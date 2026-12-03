import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'
import { useAuth } from './auth/AuthProvider'
import { Shell } from './components/Shell'
import { LoginPage } from './pages/LoginPage'
import { NodesPage } from './pages/NodesPage'
import { NodeWizardPage } from './pages/NodeWizardPage'
import { NodeProfilePage } from './pages/NodeProfilePage'
import { SimulatorPage } from './pages/SimulatorPage'
import { NodePage } from './pages/NodePage'
import { IntegrityPage } from './pages/IntegrityPage'
import { EvidencePage } from './pages/EvidencePage'
import { RawMessagePage } from './pages/RawMessagePage'
import { DeviceTypesPage } from './pages/DeviceTypesPage'
import { DeviceTypeNewPage } from './pages/DeviceTypeNewPage'
import { NotFoundPage } from './pages/NotFoundPage'
import { ChartsPage } from './pages/ChartsPage'
import { ChartBuilderPage } from './pages/ChartBuilderPage'
import { DashboardPage } from './pages/DashboardPage'
import { QueryExplorerPage } from './pages/QueryExplorerPage'

function RequireAuth({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const loc = useLocation()
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />
  return <Shell>{children}</Shell>
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/" element={<Navigate to="/nodos" replace />} />
      <Route path="/nodos" element={<RequireAuth><NodesPage /></RequireAuth>} />
      <Route path="/nodos/nuevo" element={<RequireAuth><NodeWizardPage /></RequireAuth>} />
      <Route path="/nodos/:nodeId" element={<RequireAuth><NodePage /></RequireAuth>} />
      <Route path="/nodos/:nodeId/ficha" element={<RequireAuth><NodeProfilePage /></RequireAuth>} />
      <Route path="/simulador" element={<RequireAuth><SimulatorPage /></RequireAuth>} />
      <Route path="/integridad" element={<RequireAuth><IntegrityPage /></RequireAuth>} />
      <Route path="/evidencia" element={<RequireAuth><EvidencePage /></RequireAuth>} />
      <Route path="/evidencia/:rawId" element={<RequireAuth><RawMessagePage /></RequireAuth>} />
      <Route path="/tipos" element={<RequireAuth><DeviceTypesPage /></RequireAuth>} />
      <Route path="/tipos/nuevo" element={<RequireAuth><DeviceTypeNewPage /></RequireAuth>} />
      <Route path="/graficas" element={<RequireAuth><ChartsPage /></RequireAuth>} />
      <Route path="/graficas/nueva" element={<RequireAuth><ChartBuilderPage /></RequireAuth>} />
      <Route path="/graficas/:chartId" element={<RequireAuth><ChartBuilderPage /></RequireAuth>} />
      <Route path="/en-vivo" element={<Navigate to="/graficas/nueva?tipo=live" replace />} />
      <Route path="/tableros/nuevo" element={<RequireAuth><DashboardPage /></RequireAuth>} />
      <Route path="/tableros/:dashboardId" element={<RequireAuth><DashboardPage /></RequireAuth>} />
      <Route path="/consultas" element={<RequireAuth><QueryExplorerPage /></RequireAuth>} />
      <Route path="*" element={<RequireAuth><NotFoundPage /></RequireAuth>} />
    </Routes>
  )
}
