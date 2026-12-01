/** 外站核验包前端 API 封装：与 backend/app/routers/verification.py 对应。 */
import { request } from './client'

const BASE = '/api/verification'

export interface Signer {
  signer_id: string
  name: string
  station: string
  role: string
  designated: boolean
  phone?: string
  assigned_plot_codes?: string[]
  remark?: string
}

export interface BoundaryVersion {
  boundary_version_id: string
  version_label: string
  area_mu: number
  geometry?: unknown
  boundary_sha256?: string
  created_at?: string
  note?: string
  is_current?: boolean
  corrected_by?: string
}

export interface PlotRegistryItem {
  plot_code: string
  plot_name: string
  display_name: string
  habitat_id: number
  boundary_versions: BoundaryVersion[]
}

export interface Receipt {
  receipt_id: string
  kind: string
  kind_label: string
  signer_id: string
  signer_name: string
  station: string
  plot_code: string
  plot_name: string
  boundary_version_id: string
  boundary_sha256: string
  scope_area_mu: number
  measured_area_mu: number
  completion: 'complete' | 'partial'
  completion_label: string
  measured_ratio: number
  note: string
  submission_id?: string | null
  content_fingerprint: string
  signed_at: string
  imported_at: string
}

export interface RejectedAttempt {
  at: string
  signer_id: string
  signer_name: string
  plot_code: string
  attempted_boundary_version: string
  expected_boundary_version: string
  reason: string
}

export interface PlotReconciliation {
  plot_code: string
  plot_name: string
  display_name: string
  sign_state: string
  fully_signed: boolean
  pinned_boundary_version: string
  pinned_boundary_hash: string
  scope_area_mu: number
  current_boundary_version: string
  current_area_mu: number
  boundary_changed_after_export: boolean
  verifiable_area_mu: number
  partial_measured_area_mu: number
  receipt_count: number
  complete_receipt_count: number
  partial_receipt_count: number
  rejected_attempt_count: number
  receipts: Receipt[]
  rejected_attempts: RejectedAttempt[]
}

export interface Reconciliation {
  package_id: number
  package_code: string
  status: string
  all_plots_complete: boolean
  package_return_complete: boolean
  totals: {
    plots_total: number
    plots_complete: number
    plots_pending: number
    scope_area_mu: number
    signed_verifiable_area_mu: number
    partial_evidence_area_mu: number
    rejected_attempts: number
  }
  plots: PlotReconciliation[]
  latest_conclusion: Conclusion | null
}

export interface Conclusion {
  conclusion_id: string
  package_id: number
  package_code: string
  scope: string
  covers_plot_codes: string[]
  issued_by: string
  issuer_id: string
  issuer_station: string
  issued_at: string
  verdict_code: 'complete' | 'partial'
  verdict: string
  summary: Record<string, number>
  note?: string
}

export interface Acceptance {
  acceptance_id: string
  package_id: number
  package_code: string
  restoration_id: number
  restoration_area: string
  plot_code: string
  plot_name: string
  habitat_id: number
  operator: string
  accepted_at: string
  claim_area_mu: number
  pinned_boundary_version: string
  pinned_boundary_hash: string
  scope_area_mu: number
  signed_verifiable_area_mu: number
  boundary_changed_after_export: boolean
  accepted_area_mu: number
  result: '通过' | '部分通过' | '驳回'
  reason?: string
  boundary_scope_note?: string
  package_return_complete?: boolean
  other_pending_plots?: string[]
  first_acceptance_before_package_complete?: boolean
  remark?: string
}

export interface PackageSummary {
  package_id: number
  package_code: string
  habitat_id: number
  habitat_ref: string
  exported_at: string
  exported_by: string
  status: string
  plot_count: number
  plots_complete: number
  plots_pending: number
  scope_area_mu: number
  signed_verifiable_area_mu: number
  latest_conclusion_verdict: string | null
  acceptance_count: number
}

export interface PackageDetail {
  package: {
    package_id: number
    package_code: string
    habitat_id: number
    habitat_ref: string
    exported_at: string
    exported_by: string
    status: string
    plots: Array<{
      plot_code: string
      plot_name: string
      display_name: string
      scope_area_mu: number
      sign_state: string
      snapshot: BoundaryVersion
      receipts: Receipt[]
      rejected_attempts: RejectedAttempt[]
    }>
    manifest: Record<string, unknown>
    manifest_sha256: string
    receipts: Receipt[]
    conclusions: Conclusion[]
    acceptances: Acceptance[]
    import_log: Array<{ at: string; event: string; message: string }>
  }
  reconciliation: Reconciliation
}

export interface HabitatLogRecord {
  记录编号: string
  时间: string
  环节: string
  办理内容: string
  acceptance_id?: string
  package_code?: string
  plot_code?: string
  result?: string
  accepted_area_mu?: number
  operator?: string
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(`${BASE}${path}`, init)
  let body: any = null
  try {
    body = await response.json()
  } catch {
    throw new Error(`接口返回 ${response.status}，响应无法解析`)
  }
  if (!response.ok || body?.ok === false) {
    throw new Error(body?.message || `接口请求失败（${response.status}）`)
  }
  return body as T
}

function post<T>(path: string, payload: unknown): Promise<T> {
  return api<T>(path, { method: 'POST', body: JSON.stringify(payload ?? {}) })
}

export function listSigners(): Promise<{ ok: boolean; signers: Signer[]; designated_signer_ids: string[] }> {
  return api('/personnel')
}

export function listPlots(): Promise<{ ok: boolean; plots: PlotRegistryItem[] }> {
  return api('/plots')
}

export function correctBoundary(
  plotCode: string,
  payload: { area_mu: number | string; note?: string; operator?: string; geometry?: unknown },
): Promise<{ ok: boolean; message: string; boundary_version: BoundaryVersion }> {
  return post(`/plots/${encodeURIComponent(plotCode)}/boundary-corrections`, payload)
}

export function exportPackage(payload: {
  habitat_id?: number
  plot_codes?: string[]
  exported_by?: string
}): Promise<{ ok: boolean; message: string; package: PackageDetail['package']; reconciliation: Reconciliation }> {
  return post('/packages/export', payload)
}

export function listPackages(): Promise<{ ok: boolean; packages: PackageSummary[] }> {
  return api('/packages')
}

export function getPackage(packageId: number): Promise<PackageDetail & { ok: boolean }> {
  return api(`/packages/${packageId}`)
}

export async function downloadPackageFile(packageId: number, packageCode: string): Promise<void> {
  const response = await request(`${BASE}/packages/${packageId}/file`)
  if (!response.ok) throw new Error('核验包文件下载失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `外站核验包-${packageCode}.json`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export interface SignbackPayload {
  signer_id: string
  plot_code: string
  measured_area_mu: number | string
  completion: 'complete' | 'partial'
  boundary_version_id?: string
  submission_id?: string
  note?: string
  signed_at?: string
}

export function submitSignback(
  packageId: number,
  payload: SignbackPayload,
): Promise<{ ok: boolean; duplicate: boolean; message: string; receipt: Receipt; reconciliation: Reconciliation }> {
  return post(`/packages/${packageId}/signbacks`, payload)
}

export function continuePlot(
  packageId: number,
  plotCode: string,
  payload: Omit<SignbackPayload, 'plot_code'>,
): Promise<{ ok: boolean; duplicate: boolean; message: string; receipt: Receipt; reconciliation: Reconciliation }> {
  return post(`/packages/${packageId}/plots/${encodeURIComponent(plotCode)}/continue`, payload)
}

export function issueConclusion(
  packageId: number,
  payload: { signer_id: string; note?: string },
): Promise<{ ok: boolean; message: string; conclusion: Conclusion; package: PackageDetail['package']; reconciliation: Reconciliation }> {
  return post(`/packages/${packageId}/conclusion`, payload)
}

export function acceptRestoration(payload: {
  restoration_id: number
  plot_code?: string
  package_id?: number
  operator?: string
  accepted_area_mu?: number | string
  remark?: string
}): Promise<{ ok: boolean; duplicate: boolean; message: string; acceptance: Acceptance; habitat_continuation_record: HabitatLogRecord | null }> {
  return post('/acceptances', payload)
}

export function listContinuationRecords(habitatId: number): Promise<{ ok: boolean; habitat_id: number; records: HabitatLogRecord[]; total: number }> {
  return api(`/habitat/${habitatId}/continuation-records`)
}

export interface ScenarioStep {
  step: string
  ok: boolean
  detail: string
  [key: string]: unknown
}

export function runScenarioOnServer(): Promise<{
  ok: boolean
  package_code: string
  package_id: number
  steps: ScenarioStep[]
  all_passed: boolean
  reconciliation: Reconciliation
  habitat_records: HabitatLogRecord[]
}> {
  return post('/scenario/run', {})
}
