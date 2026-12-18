import { request } from './client'
import { queryRequest } from './serverRequests'
import type { AlarmIncident, AlarmStatus } from '../types/alarms'
import type { AlarmCenter, AlarmReportConfiguration } from './generated/types.gen'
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

export function deleteAlarmReport(reportId: string, deviceId: string) {
  return request<boolean>(`/api/v1/alarms/reports/${encodeURIComponent(reportId)}`, {
    method: 'DELETE', ...alarmOptions({ deviceId }),
  })
}

export const alarmPageSize = 10

export function readAlarmCenter(
  filters: { status: string; severity: string }, incidentPage: number, reportPage: number, signal: AbortSignal,
): Promise<AlarmCenter> {
  const query = new URLSearchParams({
    incident_page: String(incidentPage), report_page: String(reportPage), page_size: String(alarmPageSize),
  })
  if (filters.status) query.set('status', filters.status)
  if (filters.severity) query.set('severity', filters.severity)
  return request<AlarmCenter>(`/api/v1/alarm-center?${query}`, { signal })
}
