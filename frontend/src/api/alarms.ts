import { request } from './client'
import { queryRequest } from './serverRequests'
import type { AlarmIncidentPage, AlarmReport, AlarmReportPage, AlarmIncident, AlarmStatus } from '../types/alarms'
import type { AlarmReportConfiguration } from './generated/types.gen'
import type { ReadOptions } from '../types/api'

type AlarmOptions = ReadOptions & { deviceId?: string }

function alarmOptions({ signal, deviceId }: AlarmOptions) {
  return { signal, headers: deviceId ? { 'X-Production-Line': deviceId } : undefined }
}

const reportConfigUrl = '/api/v1/configuration/alarm-reports'

export function getAlarmReportConfiguration(signal: AbortSignal) {
  return request<AlarmReportConfiguration>(reportConfigUrl, { signal })
}

export function saveAlarmReportConfiguration(config: AlarmReportConfiguration) {
  return request<AlarmReportConfiguration>(reportConfigUrl, { method: 'PUT', body: JSON.stringify(config) })
}

export function getAlarmStatus(options: AlarmOptions = {}) {
  return request<AlarmStatus>('/api/v1/alarms/status', alarmOptions(options))
}

export function listAlarmIncidents({ status = '', limit = 100 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ limit: String(limit) })
  if (status) query.set('status', status)
  return queryRequest<AlarmIncident[]>(`/api/v1/alarms/incidents?${query}`, alarmOptions(options))
}

export function listAlarmIncidentPage({ status = '', severity = '', page = 1, pageSize = 15 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (status) query.set('status', status)
  if (severity) query.set('severity', severity)
  return request<AlarmIncidentPage>(`/api/v1/alarms/incidents/page?${query}`, alarmOptions(options))
}

export function deleteAlarmReport(reportId: string, deviceId: string) {
  return request<boolean>(`/api/v1/alarms/reports/${encodeURIComponent(reportId)}`, {
    method: 'DELETE', ...alarmOptions({ deviceId }),
  })
}

export function listAlarmReports({ limit = 50 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ limit: String(limit) })
  return request<AlarmReport[]>(`/api/v1/alarms/reports?${query}`, alarmOptions(options))
}

export function listAlarmReportPage({ page = 1, pageSize = 10 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  return request<AlarmReportPage>(`/api/v1/alarms/reports/page?${query}`, alarmOptions(options))
}
