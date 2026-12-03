// Alta robusta de nodos: ficha versionada, fotos, kit de conexión, validador y simulador.
// Tipos del OpenAPI (schema.d.ts, generado) y llamadas; separado de endpoints.ts a propósito.
import { ApiError, buildUrl, getJson, getTokens, request, sendJson } from './client'
import type { components } from './schema'

type S = components['schemas']

export type NodeProfileIn = S['NodeProfileIn']
export type NodeProfile = S['NodeProfile']
export type NodeOnboard = S['NodeOnboard']
export type NodeOnboarded = S['NodeOnboarded']
export type Photo = S['Photo']
export type OnboardingKit = S['OnboardingKit']
export type Snippet = S['Snippet']
export type ContractCheckResult = S['ContractCheckResult']
export type CheckFinding = S['CheckFinding']
export type SimConfig = S['SimConfig']
export type SimField = S['SimField']
export type Simulation = S['Simulation']
export type SimulationCreate = S['SimulationCreate']
export type SimulationUpdate = S['SimulationUpdate']
export type DeviceTypeFields = S['DeviceTypeFields']
export type Platform = S['Hardware']['platform']

const enc = encodeURIComponent

async function putJson<T>(path: string, body: unknown): Promise<T> {
  const res = await request('PUT', path, { body })
  return (await res.json()) as T
}

export const onboardingApi = {
  onboard: (tenant: string, body: NodeOnboard) => sendJson<NodeOnboarded>('POST', `/tenants/${enc(tenant)}/nodes/onboard`, body),
  profile: (nodeId: string) => getJson<NodeProfile>(`/nodes/${enc(nodeId)}/profile`),
  profileVersions: (nodeId: string) => getJson<NodeProfile[]>(`/nodes/${enc(nodeId)}/profile/versions`),
  updateProfile: (nodeId: string, body: S['NodeProfileUpdate']) => putJson<NodeProfile>(`/nodes/${enc(nodeId)}/profile`, body),
  kit: (nodeId: string) => getJson<OnboardingKit>(`/nodes/${enc(nodeId)}/onboarding-kit`),
  check: (nodeId: string, payload: string, topic?: string) =>
    sendJson<ContractCheckResult>('POST', `/nodes/${enc(nodeId)}/contract-check`, topic ? { payload, topic } : { payload }),
  typeFields: (id: string, version: number) => getJson<DeviceTypeFields>(`/device-types/${enc(id)}/versions/${version}/fields`),

  /** Sube la foto tal cual (cuerpo binario). */
  uploadPhoto: async (nodeId: string, file: Blob): Promise<Photo> => {
    const t = getTokens()
    const res = await fetch(buildUrl(`/nodes/${enc(nodeId)}/photos`), {
      method: 'POST',
      headers: { 'Content-Type': file.type, ...(t?.access ? { Authorization: `Bearer ${t.access}` } : {}) },
      body: file,
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = ((await res.json()) as { detail?: string }).detail ?? detail
      } catch {
        /* sin cuerpo */
      }
      throw new ApiError({ type: 'about:blank', title: 'No se pudo subir la foto', status: res.status, detail })
    }
    return (await res.json()) as Photo
  },
  photoBlob: async (nodeId: string, photoId: number): Promise<Blob> => {
    const res = await request('GET', `/nodes/${enc(nodeId)}/photos/${photoId}`)
    return res.blob()
  },

  simulations: (tenant: string) => getJson<Simulation[]>(`/tenants/${enc(tenant)}/simulations`),
  createSimulation: (tenant: string, body: SimulationCreate) => sendJson<Simulation>('POST', `/tenants/${enc(tenant)}/simulations`, body),
  updateSimulation: (nodeId: string, body: SimulationUpdate) => sendJson<Simulation>('PATCH', `/simulations/${enc(nodeId)}`, body),
}

/** Lee un archivo como base64 sin el prefijo data:. */
export function fileToBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).split(',', 2)[1] ?? '')
    r.onerror = () => reject(r.error)
    r.readAsDataURL(file)
  })
}
