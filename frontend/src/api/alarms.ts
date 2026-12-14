import type { AlarmIncidentPage, AlarmReport, AlarmReportPage, AlarmIncident, AlarmStatus } from '../types/alarms'
import type { ReadOptions } from '../types/api'
import { request } from './client.ts'

type AlarmOptions = ReadOptions & { deviceId?: string }

function alarmOptions({ signal, deviceId }: AlarmOptions) {
  return { signal, headers: deviceId ? { 'X-Production-Line': deviceId } : undefined }
}

export function getAlarmStatus(options: AlarmOptions = {}) {
  return request<AlarmStatus>('/api/v1/alarms/status', alarmOptions(options))
}

export function listAlarmIncidents({ status = '', limit = 100 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ limit: String(limit) })
  if (status) query.set('status', status)
  return request<AlarmIncident[]>(`/api/v1/alarms/incidents?${query}`, alarmOptions(options))
}

export function listAlarmIncidentPage({ status = '', severity = '', page = 1, pageSize = 15 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (status) query.set('status', status)
  if (severity) query.set('severity', severity)
  return request<AlarmIncidentPage>(`/api/v1/alarms/incidents/page?${query}`, alarmOptions(options))
}

export function listAlarmReports({ limit = 50 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ limit: String(limit) })
  return request<AlarmReport[]>(`/api/v1/alarms/reports?${query}`, alarmOptions(options))
}

export function listAlarmReportPage({ page = 1, pageSize = 10 } = {}, options: AlarmOptions = {}) {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  return request<AlarmReportPage>(`/api/v1/alarms/reports/page?${query}`, alarmOptions(options))
}
