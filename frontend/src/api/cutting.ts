import { toError } from '../utils/errors'
import { mutateRequest } from './serverRequests'
import type { ConfirmTaskRequest, ConfirmTasksRequest, RevokeTaskRequest, CorrectTaskRequest, ConfirmationBatch, WorkshopReportInfo, LatestProductionDate, ReportAccepted, AnalysisRequest as ApiAnalysisRequest, AnalysisVersion, MyConfirmedTasks, MyConfirmedTasksApiV1WorkshopMyConfirmedTasksGetData } from './generated/types.gen'
import type { ConfirmationAudit, TaskConfirmation, AnalysisRequest, AnalysisResult, LeadershipReport, ReportCreateRequest, ReportJob, WorkshopQuery, WorkshopRangeQuery, WorkshopResult } from '../types/reports'
import type { Items, ReadOptions } from '../types/api'
import { reportCache, REPORT_VIEW_CACHE_TTL } from './reportCache.ts'
import { readReport, REPORT_POLL_LIMIT, waitForReportPoll } from './reportRequests.ts'
import { request } from './client.ts'
import { getContextGeneration, getDeviceId } from '../state/deviceContext.ts'


export type MyConfirmedTasksQuery = NonNullable<MyConfirmedTasksApiV1WorkshopMyConfirmedTasksGetData['query']>
export function listMyConfirmedTasks(query: MyConfirmedTasksQuery, { signal }: ReadOptions = {}) {
  const { start_date, end_date, page, page_size } = query
  const parameters = new URLSearchParams({ start_date, end_date })
  if (page != null) parameters.set('page', String(page))
  if (page_size != null) parameters.set('page_size', String(page_size))
  return request<MyConfirmedTasks>(`/api/v1/workshop/my-confirmed-tasks?${parameters}`, { signal })
}

function invalidateWorkshopReports() {
  reportCache.invalidate('workshop', 'tasks')
  reportCache.invalidate('workshop', 'range')
}

export function listWorkshopTasks(values: WorkshopQuery, { force = false, signal, warmup = false }: ReadOptions = {}) {
  const { key, source, lineId } = workshopTaskSource(values)
  return reportCache.read(key, signal => request<WorkshopResult>(warmup ? source + '&warmup=true' : source, { signal }),
    { ttl: REPORT_VIEW_CACHE_TTL, force, signal, cacheScope: lineId })
}

export function workshopTaskSource({ reportDate, projectName = '', confirmationStatus = 'all', sortMode = 'manager', page = 1, pageSize = 10 }: WorkshopQuery) {
  const query = new URLSearchParams({
    report_date: reportDate,
    confirmation_status: confirmationStatus,
    sort_mode: sortMode,
    page: String(page),
    page_size: String(pageSize),
  })
  if (projectName) query.set('project_name', projectName)
  const key = ['workshop', 'tasks', query.toString()]
  return { key, source: `/api/v1/workshop/tasks?${query}`, lineId: getDeviceId() }
}

export function listWorkshopRangeTasks(values: WorkshopRangeQuery, options: ReadOptions<WorkshopResult> = {}) {
  const { key, source } = workshopRangeSource(values)
  return readReport<WorkshopResult>(key, source, options)
}

export function workshopRangeSource({ startDate, endDate, projectName = '', taskId = '', confirmationStatus = 'all', page = 1, pageSize = 10 }: WorkshopRangeQuery) {
  const query = new URLSearchParams({
    start_date: startDate,
    end_date: endDate,
    confirmation_status: confirmationStatus,
    page: String(page),
    page_size: String(pageSize),
  })
  if (projectName) query.set('project_name', projectName)
  if (taskId) query.set('task_id', taskId)
  return { key: ['workshop', 'range', query.toString()], source: `/api/v1/workshop/range?${query}`, lineId: getDeviceId() }
}

export function generateWorkshopDailyReport(reportDate: string, { signal }: ReadOptions = {}) {
  return mutateRequest<WorkshopReportInfo>('/api/v1/workshop/reports', {
    method: 'POST',
    body: JSON.stringify({ report_date: reportDate } satisfies ConfirmTaskRequest),
    signal,
  }).then((data) => { invalidateWorkshopReports(); return data })
}

export function getLatestWorkshopProductionDate(onOrBefore: string, options: ReadOptions<LatestProductionDate> = {}) {
  const query = new URLSearchParams({ on_or_before: onOrBefore })
  return readReport<LatestProductionDate>(['workshop', 'latest', query.toString()], `/api/v1/workshop/latest-date?${query}`, options)
}

export function confirmWorkshopTasks(taskIds: string[], reportDate: string, snapshotRevisions: Record<string, number>) {
  return mutateRequest<ConfirmationBatch>('/api/v1/workshop/tasks/confirm', {
    method: 'POST',
    body: JSON.stringify({ report_date: reportDate, task_ids: taskIds, snapshot_revisions: snapshotRevisions } satisfies ConfirmTasksRequest),
  }).then((data) => { invalidateWorkshopReports(); return data })
}

export function revokeWorkshopTask(taskId: string, reportDate: string, reason: string) {
  return mutateRequest(`/api/v1/workshop/tasks/${encodeURIComponent(taskId)}/revoke`, {
    method: 'POST',
    body: JSON.stringify({ report_date: reportDate, reason } satisfies RevokeTaskRequest),
  }).then((data) => { invalidateWorkshopReports(); return data })
}

export function correctWorkshopTask(taskId: string, { reportDate, action, workerId = null, reason }: { reportDate: string; action: CorrectTaskRequest['action']; workerId?: string | null; reason: string }) {
  return mutateRequest(`/api/v1/workshop/tasks/${encodeURIComponent(taskId)}/correct`, {
    method: 'POST',
    body: JSON.stringify({ report_date: reportDate, action, worker_id: workerId, reason } satisfies CorrectTaskRequest),
  }).then((data) => { invalidateWorkshopReports(); return data })
}

export function listWorkshopConfirmationAudits({ reportDate, taskId, limit = 30 }: { reportDate: string; taskId: string; limit?: number }, signal: AbortSignal) {
  const query = new URLSearchParams({ report_date: reportDate, task_id: taskId, limit: String(limit) })
  return request<Items<ConfirmationAudit>>(`/api/v1/workshop/confirmation-audits?${query}`, { signal })
}

export function createReport(form: ReportCreateRequest, { idempotencyKey, deviceId }: { idempotencyKey?: string; deviceId?: string } = {}) {
  return mutateRequest<ReportAccepted>('/api/v1/reports', {
    method: 'POST',
    body: JSON.stringify(form),
    headers: { ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
      ...(deviceId ? { 'X-Production-Line': deviceId } : {}) },
  })
}

export function getReportStatus(reportId: string, { signal, deviceId }: ReadOptions & { deviceId?: string } = {}) {
  return request<ReportJob>(`/api/v1/reports/${encodeURIComponent(reportId)}/status`, {
    signal, headers: deviceId ? { 'X-Production-Line': deviceId } : undefined,
  })
}

export function getLeadershipReport(reportMonth: string, { lineId = getDeviceId(), ...options }: ReadOptions<LeadershipReport> & { lineId?: string } = {}) {
  const query = new URLSearchParams({ report_month: reportMonth })
  if (lineId) query.set('device_id', lineId)
  return readReport<LeadershipReport>(['leadership', reportMonth], `/api/v1/leadership-report?${query}`, { ...options, cacheScope: lineId })
}

export function getLeadershipRange(startDate: string, endDate: string, options: ReadOptions<LeadershipReport> = {}) {
  const query = new URLSearchParams({ start_date: startDate, end_date: endDate })
  return readReport<LeadershipReport>(['leadership', 'range', query.toString()], `/api/v1/leadership-report?${query}`, options)
}

export async function analyzeReport({ reportType, reportDate, periodStart, periodEnd, summaryPeriodStart, summaryPeriodEnd, dataVersion, workshopScope, force = false }: AnalysisRequest, { signal }: ReadOptions = {}) {
  const line = getDeviceId()
  const session = getContextGeneration()
  const body = JSON.stringify({
    report_type: reportType,
    report_date: reportDate,
    period_start: periodStart,
    period_end: periodEnd,
    summary_period_start: summaryPeriodStart,
    summary_period_end: summaryPeriodEnd,
    data_version: dataVersion || undefined,
    workshop_scope: workshopScope,
    force,
  } satisfies ApiAnalysisRequest)
  for (let attempt = 0; ; attempt++) {
    try {
      return await mutateRequest<AnalysisResult>('/api/v1/analysis', {
        method: 'POST', signal, body, headers: { 'X-Production-Line': line },
      })
    } catch (caught) {
      // Only this response guarantees that the model has not started.
      const error = toError(caught)
      if (error.status !== 503 || error.code !== 'snapshot_refresh_busy' || attempt >= REPORT_POLL_LIMIT) throw error
      await waitForReportPoll(signal)
      if (getDeviceId() !== line || getContextGeneration() !== session) throw new DOMException('会话已切换', 'AbortError')
    }
  }
}

export function getLatestAnalysis({ reportType, reportDate }: Pick<AnalysisRequest, 'reportType' | 'reportDate'>, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({ report_type: reportType, report_date: reportDate })
  return request<AnalysisResult | null>(`/api/v1/analysis/latest?${query}`, { signal })
}

export function getAnalysisVersion({ reportType, reportDate }: Pick<AnalysisRequest, 'reportType' | 'reportDate'>, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({
    report_type: reportType,
    report_date: reportDate,
  })
  return request<AnalysisVersion | null>(`/api/v1/analysis/version?${query}`, { signal })
}
