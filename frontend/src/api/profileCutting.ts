import { request } from './client'
import type { ProfileCuttingAnalysisRequest, ProfileCuttingMonthlyReport, ProfileCuttingReport, ReportAnalysis } from './generated/types.gen'
import { readReport, type ReportViewOptions } from './reportRequests.ts'

export function getProfileCuttingReport(lineId: string, period: { start: string; end: string; page: number; task_status?: ProfileCuttingReport['task_status'] }, options: ReportViewOptions<ProfileCuttingReport>) {
  const { key, source } = profileReportSource(lineId, period)
  return readReport<ProfileCuttingReport>(key, source, { ...options, cacheScope: lineId })
}

export function profileReportSource(lineId: string, period: Pick<ProfileCuttingReport, 'start' | 'end' | 'page'> & { task_status?: ProfileCuttingReport['task_status'] }) {
  const query = new URLSearchParams({ start: period.start, end: period.end, page: String(period.page) })
  if (period.task_status) query.set('task_status', period.task_status)
  return { key: ['profile-cutting', 'report', query.toString()], source: `/api/v1/profile-cutting/report?${query}`, lineId }
}

export function getProfileCuttingMonthly(lineId: string, today: string, options: ReportViewOptions<ProfileCuttingMonthlyReport>) {
  const { key, source } = profileMonthsSource(lineId, today)
  return readReport<ProfileCuttingMonthlyReport>(key, source, { ...options, cacheScope: lineId })
}

export function profileMonthsSource(lineId: string, today: string) {
  return { key: ['profile-cutting', 'monthly', today], source: '/api/v1/profile-cutting/monthly', lineId }
}

export function analyzeProfileCutting(lineId: string, payload: ProfileCuttingAnalysisRequest, signal: AbortSignal) {
  return request<ReportAnalysis>('/api/v1/profile-cutting/analysis', {
    method: 'POST', body: JSON.stringify(payload), signal, headers: { 'X-Production-Line': lineId },
  })
}
