import type { WeldingAnalysis, WeldingPart, WeldingQuery, WeldingReport, WeldingReportKind, WeldingReportType } from '../types/welding'
import type { WeldingDailyWait, WeldingWorkpieceJobs, WeldingWorkpiecesReport } from './generated/types.gen'
import { request } from './client.ts'
import { getDeviceId } from './deviceContext.ts'
import { recentTwelveMonthStart, reportToday } from './reportDates.ts'
import { readReport, type ReportReadMode } from './reportRequests.ts'
import { throwIfAborted, waitWithSignal } from '../utils/abort.ts'

const paths = { dashboard: 'dashboard', daily: 'statistics/daily', parts: 'parts', jobs: 'jobs', equipment: 'equipment/summary', workpieces: 'workpieces' }
type WeldingPage = WeldingReportKind | 'workpieces'
type WeldingPageResult<K> = K extends 'workpieces' ? WeldingWorkpiecesReport
  : K extends 'dashboard' ? WeldingReport<'jobs'> : K extends WeldingReportType ? WeldingReport<K> : never

export function weldingQuery<T extends object>(values: T): Partial<T> {
  return Object.fromEntries(Object.entries(values).filter(([, value]) => value !== '' && value !== null && value !== undefined)) as Partial<T>
}

export function getWeldingReport<K extends WeldingPage>(kind: K, values: WeldingQuery, signal?: AbortSignal, force = false, { lineId = getDeviceId(), onPreparing, onCached, refresh = force, mode }: { lineId?: string; onCached?: (data: WeldingPageResult<K>) => void; onPreparing?: () => void; refresh?: boolean; mode?: ReportReadMode } = {}) {
  const { key, source } = weldingReportSource(kind, values, lineId)
  return readReport(key, source, { signal, mode: mode ?? (force ? refresh ? 'refresh' : 'reload' : 'read'), cacheScope: lineId, onPreparing, onCached })
}

export function weldingReportSource<K extends WeldingPage>(kind: K, values: WeldingQuery, lineId: string) {
  const filters = { anomalies_only: false, page: 1, page_size: 20, sort_by: 'time', descending: true, ...weldingQuery(values) }
  if (kind === 'dashboard') Object.assign(filters, { page: 1, page_size: 10, sort_by: 'time', descending: true })
  const key = new URLSearchParams(Object.entries(filters).map(([name, value]) => [name, String(value)]))
  key.sort()
  const source = (sharedSignal: AbortSignal, requestRefresh: boolean) => {
    if (!lineId) throw new Error('请先选择焊接产线')
    const query = new URLSearchParams(Object.entries({ ...weldingQuery(values), ...(requestRefresh ? { refresh: 'true' } : {}) }).map(([key, value]) => [key, String(value)]))
    return request<WeldingPageResult<K>>(`/api/v1/welding/${paths[kind]}?${query}`, { signal: sharedSignal, headers: { 'X-Production-Line': lineId } })
  }
  return { key: ['welding', kind, key.toString()], source, lineId }
}
export function getWeldingWorkpieceJobs(lineId: string, values: WeldingQuery, serial: string,
  page: number, pageSize: number, signal: AbortSignal, snapshotVersion?: string | null) {
  const filters = snapshotVersion
    ? { ...values, snapshot_version: snapshotVersion, workpiece_serial: serial, detail_page: page, detail_page_size: pageSize }
    : { ...values, serial_number: serial, page, page_size: pageSize }
  const query = new URLSearchParams(Object.entries(weldingQuery(filters)).map(([name, value]) => [name, String(value)]))
  return request<WeldingWorkpieceJobs>(`/api/v1/welding/workpieces/jobs?${query}`, { signal, headers: { 'X-Production-Line': lineId } })
}
export function getWeldingPart(id: number, page: number, signal?: AbortSignal) {
  return request<WeldingPart>(`/api/v1/welding/parts/${encodeURIComponent(id)}?page=${page}&page_size=10`, { signal })
}
export function getWeldingDailyWait(lineId: string, day: string, signal: AbortSignal) {
  const query = new URLSearchParams({ day })
  return request<WeldingDailyWait>(`/api/v1/welding/statistics/daily-wait?${query}`, {
    signal, headers: { 'X-Production-Line': lineId },
  })
}
export function weldingMonthsSource(lineId: string, projectNo: string, deviceNo: string) {
  const end = reportToday()
  const query = new URLSearchParams({ start: recentTwelveMonthStart(end), end })
  if (projectNo) query.set('project_no', projectNo)
  if (deviceNo) query.set('device_no', deviceNo)
  return { key: ['welding', 'monthly', query.toString()], source: `/api/v1/welding/statistics/monthly?${query}`, lineId }
}
export function analyzeWelding(reportType: Exclude<WeldingReportKind, 'dashboard'>, query: WeldingQuery, version: string, signal?: AbortSignal, lineId = getDeviceId(), force = false) {
  return request<WeldingAnalysis>('/api/v1/welding/analysis', { method: 'POST', body: JSON.stringify({ report_type: reportType, query: weldingQuery(query), data_version: version, force }), signal, headers: { 'X-Production-Line': lineId } })
}
export function getLatestWeldingAnalysis(reportType: Exclude<WeldingReportKind, 'dashboard'>, values: WeldingQuery, version: string, signal?: AbortSignal, lineId = getDeviceId()) {
  const query = new URLSearchParams(Object.entries({ ...weldingQuery(values), report_type: reportType, data_version: version })
    .map(([name, value]) => [name, String(value)]))
  const result = request<WeldingAnalysis | null>(`/api/v1/welding/analysis/latest?${query}`, { signal, headers: { 'X-Production-Line': lineId } })
  return signal ? waitWithSignal(result, signal) : result
}
export async function downloadWelding(url: string, filename: string, signal?: AbortSignal) {
  throwIfAborted(signal)
  const { blob } = await request(url, { signal, responseType: 'blob' })
  throwIfAborted(signal)
  const extension = filename.split('.').pop()
  const formats: Record<string, string> = { pdf: 'application/pdf', csv: 'text/csv', html: 'text/html' }
  const expected = formats[extension || '']
  if (expected && !blob.type.includes(expected)) throw new Error('服务器返回的文件格式不正确，请重试')
  const objectUrl = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(objectUrl), 60000)
}
