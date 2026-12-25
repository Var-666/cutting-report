import { request } from './client'
import { mutateRequest } from './serverRequests'
import type { AutomationConfigurationRequestWritable as AutomationConfigurationRequest, ScheduleEnabledRequest, ScheduledRun, Deleted, Queued, Resolved } from './generated/types.gen'
import type { SaveResult } from '../types/configuration'
import type { AutomationConfiguration, AutomationSchedule, DeliveryResolutionRequest, AutomationStatus, EmailDelivery, SchedulePayload, EmailResolution } from '../types/automation'
import type { Items, Page, ReadOptions } from '../types/api'
import type { ManualRunPreview, ManualRunConfirmation } from './generated/types.gen'

const headers = { 'X-Production-Line': '' }

export function getAutomationStatus(signal?: AbortSignal) {
  return request<AutomationStatus>('/api/v1/automation/status', { headers, signal })
}

export function getAutomationConfiguration(signal?: AbortSignal) {
  return request<AutomationConfiguration>('/api/v1/automation/configuration', { headers, signal })
}

export function saveAutomationConfiguration(payload: AutomationConfigurationRequest) {
  return request<SaveResult>('/api/v1/automation/configuration', {
    headers,
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function listAutomationSchedules(signal?: AbortSignal) {
  return request<Items<AutomationSchedule>>('/api/v1/automation/schedules', { headers, signal })
}

export function saveAutomationSchedule(payload: SchedulePayload, scheduleId = '') {
  const url = scheduleId
    ? `/api/v1/automation/schedules/${encodeURIComponent(scheduleId)}`
    : '/api/v1/automation/schedules'
  return request<AutomationSchedule>(url, {
    headers,
    method: scheduleId ? 'PUT' : 'POST',
    body: JSON.stringify(payload),
  })
}

export function setAutomationScheduleEnabled(scheduleId: string, payload: ScheduleEnabledRequest) {
  return request<AutomationSchedule>(`/api/v1/automation/schedules/${encodeURIComponent(scheduleId)}`, {
    headers,
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function deleteAutomationSchedule(scheduleId: string) {
  return mutateRequest<Deleted>(`/api/v1/automation/schedules/${encodeURIComponent(scheduleId)}`, {
    headers,
    method: 'DELETE',
  })
}

export function previewAutomationSchedule(scheduleId: string, signal: AbortSignal) {
  return request<ManualRunPreview>(`/api/v1/automation/schedules/${encodeURIComponent(scheduleId)}/run-preview`, {
    headers, signal, cache: 'no-store',
  })
}

export function runAutomationSchedule(scheduleId: string, confirmation: ManualRunConfirmation) {
  return mutateRequest<ScheduledRun>(`/api/v1/automation/schedules/${encodeURIComponent(scheduleId)}/run`, {
    headers,
    method: 'POST',
    body: JSON.stringify(confirmation),
  })
}

export function getAutomationRun(runId: string, { signal }: ReadOptions = {}) {
  return request<ScheduledRun>(`/api/v1/automation/runs/${encodeURIComponent(runId)}`, { signal, headers })
}

export function cancelAutomationRun(runId: string) {
  return mutateRequest<ScheduledRun>(`/api/v1/automation/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST', headers })
}

export function listEmailDeliveries({ page = 1, pageSize = 20, search = '' } = {}, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (search.trim()) query.set('search', search.trim())
  return request<Page<EmailDelivery>>(`/api/v1/automation/deliveries?${query}`, { signal, headers })
}

export function retryEmailDelivery(deliveryId: string) {
  return mutateRequest<Queued>(`/api/v1/automation/deliveries/${encodeURIComponent(deliveryId)}/retry`, {
    headers,
    method: 'POST',
  })
}

export function deleteEmailDelivery(deliveryId: string) {
  return mutateRequest<Deleted>(`/api/v1/automation/deliveries/${encodeURIComponent(deliveryId)}`, {
    headers,
    method: 'DELETE',
  })
}

export function resolveEmailDelivery(deliveryId: string, payload: DeliveryResolutionRequest) {
  return request<Resolved>(`/api/v1/automation/deliveries/${encodeURIComponent(deliveryId)}/resolve`, {
    headers,
    method: 'POST', body: JSON.stringify(payload),
  })
}

export function listEmailDeliveryResolutions(deliveryId: string, { signal }: ReadOptions = {}) {
  return request<Items<EmailResolution>>(`/api/v1/automation/deliveries/${encodeURIComponent(deliveryId)}/resolutions`, { signal, headers })
}
