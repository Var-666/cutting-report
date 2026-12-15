import { request } from './client.ts'
import type { ProfileCuttingAnalysisRequest, ProfileCuttingMonthlyReport, ProfileCuttingReport, ReportAnalysis } from './generated/types.gen'
import { readReport, type ReportReadOptions } from './reportRequests.ts'

export function getProfileCuttingReport(lineId: string, period: { start: string; end: string; page: number; task_status?: ProfileCuttingReport['task_status'] }, options: ReportReadOptions) {
  const query = new URLSearchParams({ start: period.start, end: period.end, page: String(period.page) })
  if (period.task_status) query.set('task_status', period.task_status)
  return readReport(`profile-cutting:${lineId}:report:${query}`, (signal, refresh) =>
    request<ProfileCuttingReport>(`/api/v1/profile-cutting/report?${query}${refresh ? '&refresh=true' : ''}`, {
      signal, headers: { 'X-Production-Line': lineId },
    }), { ...options, cacheScope: lineId })
}

export function getProfileCuttingMonthly(lineId: string, today: string, options: ReportReadOptions) {
  return readReport(`profile-cutting:${lineId}:monthly:${today}`, (signal, refresh) =>
    request<ProfileCuttingMonthlyReport>(`/api/v1/profile-cutting/monthly${refresh ? '?refresh=true' : ''}`, {
      signal, headers: { 'X-Production-Line': lineId },
    }), { ...options, cacheScope: lineId })
}

export function analyzeProfileCutting(lineId: string, payload: ProfileCuttingAnalysisRequest, signal: AbortSignal) {
  return request<ReportAnalysis>('/api/v1/profile-cutting/analysis', {
    method: 'POST', body: JSON.stringify(payload), signal, headers: { 'X-Production-Line': lineId },
  })
}
