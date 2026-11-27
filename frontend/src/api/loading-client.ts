/** 装车核销 API 客户端：装车页、扫码、补印、过磅交接与发运工作台。 */
import { fetchJson, request } from './client'

const API = '/api/loading'

export interface LoadingBox {
  id: number
  box_no: string
  packing_id: number
  batch_no: string
  net_weight: number | null
  status: string
  page_no: string | null
  sheet_version: number | null
  writeoff_id: number | null
  reprint_of: number | null
  replacement_box_id: number | null
  created_at: string
  [key: string]: string | number | null
}

export interface SheetRow {
  row_no: number
  box_id: number
  box_no: string
  batch_no: string
  net_weight: number | null
  scan_status: string
  scan_id: number | null
  writeoff_status: string
  writeoff_id: number | null
  当前箱状态: string
  箱有效: boolean
}

export interface PrintBasis {
  页号: string
  版本: number
  过磅交接页号: string
  打印时间: string
  打印箱组: string[]
  打印原因: string
}

export interface SheetVersionSummary {
  version: number
  created_at: string
  reason: string
  status: string
  box_nos: string[]
  打印依据: PrintBasis
}

export interface LoadingSheet {
  page_no: string
  packing_id: number
  shipment_id: number | null
  handover_page_no: string
  status: string
  current_version: number
  version: number
  created_at: string
  reason: string
  rows: SheetRow[]
  row_count: number
  print_basis: PrintBasis
  versions_summary: SheetVersionSummary[]
}

export interface Writeoff {
  id: number
  submission_id: number | null
  shipment_id: number
  page_no: string
  sheet_version: number
  box_id: number
  box_no: string
  packing_id: number
  batch_no: string
  created_at: string
  handover_id: number | null
  打印依据: PrintBasis
}

export interface Submission {
  id: number
  shipment_id: number
  page_no: string
  sheet_version: number
  box_nos: string[]
  writeoff_ids: number[]
  created_at: string
  打印依据: PrintBasis
}

export interface Handover {
  id: number
  shipment_id: number
  page_no: string | null
  handover_page_no: string | null
  box_nos: string[]
  box_count: number
  gross_weight: number | null
  tare_weight: number | null
  net_weight: number | null
  valid: boolean
  voided: boolean
  created_at: string
}

export interface Reprint {
  id: number
  page_no: string
  sheet_version: number
  old_box_no: string
  new_box_no: string | null
  reason: string
  reported_by: string
  status: string
  replacement_box_id: number | null
  打印依据: PrintBasis
  created_at: string
  completed_at: string | null
}

export interface PageStatus {
  page_no: string
  shipment_id: number | null
  status: string
  current_version: number
  handover_page_no: string
  shipped_boxes: { box_no: string; writeoff_id: number | null; 打印依据: PrintBasis | null }[]
  remaining_boxes: { box_no: string; status: string }[]
  pending_reprint: Reprint | null
  reprints: Reprint[]
  can_continue: boolean
  can_continue_at: string | null
  说明: string
  已核销箱号: string[]
  剩余箱号: string[]
  versions: SheetVersionSummary[]
}

export interface Workbench {
  shipment_id: number
  sheets: LoadingSheet[]
  writeoffs: Writeoff[]
  submissions: Submission[]
  handovers: Handover[]
  valid_handover: Handover | null
  final_box_nos: string[]
  pages: PageStatus[]
}

export interface VerifyResult {
  shipment_id: number
  first_submission_ok: boolean
  first_submission: Submission | null
  first_submission_box_nos: string[]
  final_box_nos: string[]
  handover_box_nos: string[]
  handover_matches_final: boolean
  handover_count: number
  valid_handover: Handover | null
  writeoffs: Writeoff[]
}

export interface ConfirmablePacking {
  packing_id: number
  登记编号: string
  包装形式: string
  净含量: string
  批次号: string
  box_count: number
  ready_count: number
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(payload?.detail ? String(payload.detail) : `接口返回 ${response.status}`)
  }
  return payload as T
}

export async function listConfirmablePackings(): Promise<ConfirmablePacking[]> {
  const payload = await fetchJson<{ ok: boolean; items: ConfirmablePacking[] }>(
    `${API}/packings`,
  )
  return payload.items
}

export async function listBoxes(params: Record<string, string> = {}): Promise<LoadingBox[]> {
  const query = new URLSearchParams(params).toString()
  const payload = await fetchJson<{ ok: boolean; items: LoadingBox[] }>(
    `${API}/boxes?${query}`,
  )
  return payload.items
}

export async function registerBox(values: {
  packing_id: number
  box_no: string
  batch_no?: string
  net_weight?: number | null
  operator?: string
}): Promise<LoadingBox> {
  const payload = await postJson<{ ok: boolean; box: LoadingBox }>(`${API}/boxes`, values)
  return payload.box
}

export async function listSheets(shipmentId?: number): Promise<LoadingSheet[]> {
  const query = shipmentId ? `?shipment_id=${shipmentId}` : ''
  const payload = await fetchJson<{ ok: boolean; items: LoadingSheet[] }>(
    `${API}/sheets${query}`,
  )
  return payload.items
}

export async function createSheet(values: {
  packing_id: number
  shipment_id?: number | null
  page_no?: string | null
  handover_page_no?: string | null
  box_nos?: string[]
  operator?: string
}): Promise<LoadingSheet> {
  const payload = await postJson<{ ok: boolean; sheet: LoadingSheet }>(`${API}/sheets`, values)
  return payload.sheet
}

export async function getSheet(pageNo: string, version?: number): Promise<LoadingSheet> {
  const query = version ? `?version=${version}` : ''
  const payload = await fetchJson<{ ok: boolean; sheet: LoadingSheet }>(
    `${API}/sheets/${encodeURIComponent(pageNo)}${query}`,
  )
  return payload.sheet
}

export async function downloadSheet(
  pageNo: string,
  values: { shipment_id?: number | null; box_nos?: string[]; operator?: string },
): Promise<LoadingSheet> {
  const payload = await postJson<{ ok: boolean; sheet: LoadingSheet }>(
    `${API}/sheets/${encodeURIComponent(pageNo)}/download`,
    values,
  )
  return payload.sheet
}

export async function attachSheet(pageNo: string, shipmentId: number): Promise<LoadingSheet> {
  const payload = await postJson<{ ok: boolean; sheet: LoadingSheet }>(
    `${API}/sheets/${encodeURIComponent(pageNo)}/attach`,
    { shipment_id: shipmentId },
  )
  return payload.sheet
}

export async function scanBox(
  pageNo: string,
  values: { box_no: string; shipment_id?: number | null; version?: number; operator?: string },
): Promise<{ ok: boolean; message: string }> {
  return postJson<{ ok: boolean; message: string }>(
    `${API}/sheets/${encodeURIComponent(pageNo)}/scan`,
    values,
  )
}

export async function submitSheet(
  pageNo: string,
  values: { shipment_id: number; box_nos?: string[]; version?: number; operator?: string },
): Promise<{
  ok: boolean
  message: string
  submission_id: number | null
  writeoffs: Writeoff[]
  excluded: { box_no: string; reason: string }[]
  skipped_written: string[]
}> {
  return postJson(
    `${API}/sheets/${encodeURIComponent(pageNo)}/submit`,
    values,
  )
}

export async function reportMisprint(
  pageNo: string,
  values: { box_no: string; reason: string; reported_by?: string },
): Promise<{ ok: boolean; message: string; reprint: Reprint | null }> {
  return postJson(
    `${API}/sheets/${encodeURIComponent(pageNo)}/misprint`,
    values,
  )
}

export async function listReprints(params: Record<string, string> = {}): Promise<Reprint[]> {
  const query = new URLSearchParams(params).toString()
  const payload = await fetchJson<{ ok: boolean; items: Reprint[] }>(
    `${API}/reprints?${query}`,
  )
  return payload.items
}

export async function completeReprint(
  reprintId: number,
  newBoxNo: string,
  operator = '',
): Promise<{ ok: boolean; message: string; reprint: Reprint; new_box: LoadingBox | null }> {
  return postJson(
    `${API}/reprints/${reprintId}/complete`,
    { new_box_no: newBoxNo, operator },
  )
}

export async function getSheetStatus(pageNo: string): Promise<PageStatus> {
  const payload = await fetchJson<{ ok: boolean; status: PageStatus }>(
    `${API}/sheets/${encodeURIComponent(pageNo)}/status`,
  )
  return payload.status
}

export async function listWriteoffs(params: Record<string, string> = {}): Promise<Writeoff[]> {
  const query = new URLSearchParams(params).toString()
  const payload = await fetchJson<{ ok: boolean; items: Writeoff[] }>(
    `${API}/writeoffs?${query}`,
  )
  return payload.items
}

export async function getWorkbench(shipmentId: number): Promise<Workbench> {
  const payload = await fetchJson<{ ok: boolean; workbench: Workbench }>(
    `${API}/shipments/${shipmentId}/workbench`,
  )
  return payload.workbench
}

export async function verifyShipment(shipmentId: number): Promise<VerifyResult> {
  const payload = await fetchJson<{ ok: boolean; verify: VerifyResult }>(
    `${API}/shipments/${shipmentId}/verify`,
  )
  return payload.verify
}

export async function createHandover(values: {
  shipment_id: number
  page_no?: string | null
  box_nos?: string[]
  gross_weight?: number | null
  tare_weight?: number | null
  handover_page_no?: string | null
  operator?: string
}): Promise<{
  ok: boolean
  message: string
  handover: Handover | null
  final_box_nos?: string[]
  auto_writeoffs?: Writeoff[]
}> {
  return postJson(`${API}/handovers`, values)
}

export async function voidHandover(handoverId: number, reason: string): Promise<Handover> {
  const payload = await postJson<{ ok: boolean; handover: Handover }>(
    `${API}/handovers/${handoverId}/void`,
    { reason },
  )
  return payload.handover
}

export function loadingSheetExportUrl(pageNo: string, version?: number): string {
  const query = version ? `?version=${version}` : ''
  return `${API}/sheets/${encodeURIComponent(pageNo)}/export${query}`
}
