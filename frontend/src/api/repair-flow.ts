/** 供电检修闭环接口：阈值判定办理入口、隔离签署/重办、同一开工入口、复电与工作流查询。 */
import { request } from './client'

export type FlowResult = {
  ok: boolean
  message: string
  code?: string
  [key: string]: unknown
}

async function postJson<T = FlowResult>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}`)
  return (await response.json()) as T
}

/** 办理入口：填写可调整的电压/功率阈值与同一次采样的成对读数。 */
export function registerRepairBasis(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/power/repair-basis', payload)
}

/** 补录部件检查工单（可带原采样依据，用于已开工检查保留原依据的场景）。 */
export function registerRepairOrder(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/repair-flow/orders', payload)
}

export function signIsolation(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/repair-flow/isolation/sign', payload)
}

export function reissueIsolation(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/repair-flow/isolation/reissue', payload)
}

/** 严格开工核验：必须有同一航标未复电的有效隔离凭证 + 部件工单确认。 */
export function startOrder(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/repair-flow/start', payload)
}

/** 同一个开工入口：可接用有效隔离直接办理，或携带现场员重签信息进入重办隔离。 */
export function takeover(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/repair-flow/takeover', payload)
}

export function registerRestoration(payload: Record<string, unknown>): Promise<FlowResult> {
  return postJson('/api/repair-flow/restore', payload)
}

export function getFlowByBeacon(beacon: string): Promise<FlowView> {
  return getJson<FlowView>(`/api/repair-flow/by-beacon/${encodeURIComponent(beacon)}`)
}

export function getMaintenanceFlow(maintenanceId: number): Promise<FlowView> {
  return getJson<FlowView>(`/api/maintenance/${maintenanceId}/flow`)
}

export type FlowArtifact = {
  id: number
  status: string
  [field: string]: unknown
}

export type FlowView = {
  ok: boolean
  maintenance: (FlowArtifact & { 航标编号?: string; flow_status?: string; power_restored?: boolean }) | null
  bases: FlowArtifact[]
  orders: FlowArtifact[]
  isolations: (FlowArtifact & { 当前可放行?: boolean; 核验说明?: string })[]
  handovers: FlowArtifact[]
  rules?: Record<string, string>
  message?: string
}
