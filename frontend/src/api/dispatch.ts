import { queryRequest, mutateRequest } from './serverRequests'
import type { DispatchBatchCreateRequest, BatchCreationResult, CuttingFilePage, DispatchExecuteRequest, DispatchTrend, ListDispatchesApiV1CuttingDispatchesGetData, DispatchTrendApiV1CuttingDispatchesTrendGetData } from './generated/types.gen'
import type { CuttingCatalog, CuttingDispatch, CuttingMachine, CuttingProject, CuttingStatus, DispatchBatchItem, DispatchCreationResult } from '../types/cutting'
import type { Items, Page, ReadOptions } from '../types/api'
import { reportCache } from './reportCache.ts'
import { request } from './client.ts'

export function getCuttingStatus(scope = 'push', { signal, force = false }: ReadOptions = {}) {
  const query = new URLSearchParams({ scope })
  return reportCache.read(
    ['cutting', 'status', scope],
    (signal) => request<CuttingStatus>(`/api/v1/cutting/status?${query}`, { signal }),
    { ttl: 60000, signal, force },
  )
}

export function listCuttingProjects(keyword = '', limit = 1000, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({ limit: String(limit) })
  if (keyword) query.set('keyword', keyword)
  const url = `/api/v1/cutting/projects?${query}`
  return reportCache.read(
    ['cutting', 'projects', query.toString()],
    (signal) => request<Items<CuttingProject>>(url, { signal }),
    { ttl: 300000, signal },
  )
}

export function listCuttingCatalogs(projectId: string, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({ project_id: projectId })
  const url = `/api/v1/cutting/catalogs?${query}`
  return reportCache.read(
    ['cutting', 'catalogs', String(projectId)],
    (signal) => request<{ tree: CuttingCatalog[] }>(url, { signal }),
    { ttl: 300000, signal },
  )
}

export function listCuttingFiles({ projectId, catalogId = '', status = 'all', keyword = '', fileFormat = '', page = 1, pageSize = 10 }: { projectId: string; catalogId?: string; status?: string; keyword?: string; fileFormat?: string; page?: number; pageSize?: number }, { signal, force = false }: ReadOptions = {}) {
  const query = new URLSearchParams({
    project_id: projectId,
    status,
    page: String(page),
    page_size: String(pageSize),
  })
  if (catalogId) query.set('catalog_id', catalogId)
  if (keyword) query.set('keyword', keyword)
  if (fileFormat) query.set('file_format', fileFormat)
  const url = `/api/v1/cutting/files?${query}`
  return reportCache.read(
    ['cutting', 'files', query.toString()],
    (signal) => request<CuttingFilePage>(url, { signal }),
    { ttl: 300000, signal, force },
  )
}

export function createCuttingDispatchBatch(payload: DispatchBatchCreateRequest) {
  return mutateRequest<BatchCreationResult>('/api/v1/cutting/dispatches/batch', {
    method: 'POST',
    body: JSON.stringify(payload),
  }).finally(() => reportCache.invalidate('cutting', 'files'))
}

export type DispatchHistoryFilters = Pick<NonNullable<ListDispatchesApiV1CuttingDispatchesGetData['query']>, 'start_date' | 'end_date' | 'machine_ip' | 'date_type'>
export type DispatchTrendFilters = NonNullable<DispatchTrendApiV1CuttingDispatchesTrendGetData['query']>

export function listCuttingDispatches({ page = 1, pageSize = 10, ...filters }: DispatchHistoryFilters & { page?: number; pageSize?: number } = {}, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  for (const [key, value] of Object.entries(filters)) if (value) query.set(key, value)
  return request<Page<CuttingDispatch>>(`/api/v1/cutting/dispatches?${query}`, { signal })
}

export function getCuttingDispatchTrend(filters: DispatchTrendFilters, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) if (value) query.set(key, value)
  return request<DispatchTrend>(`/api/v1/cutting/dispatches/trend?${query}`, { signal })
}

export function getCuttingDispatch(dispatchId: string, { signal }: ReadOptions = {}) {
  return queryRequest<CuttingDispatch>(`/api/v1/cutting/dispatches/${encodeURIComponent(dispatchId)}`, { signal })
}

export function listCuttingMachines({ signal }: ReadOptions = {}) {
  return queryRequest<Items<CuttingMachine>>('/api/v1/cutting/machines', { signal })
}

export function executeCuttingDispatch(dispatchId: string, segmentName?: string) {
  return mutateRequest<CuttingDispatch>(`/api/v1/cutting/dispatches/${encodeURIComponent(dispatchId)}/execute`, {
    method: 'POST',
    ...(segmentName !== undefined ? { body: JSON.stringify({ segment_name: segmentName } satisfies DispatchExecuteRequest) } : {}),
  }).finally(() => reportCache.invalidate('cutting', 'files'))
}

export function cancelCuttingDispatch(dispatchId: string) {
  return mutateRequest<CuttingDispatch>(`/api/v1/cutting/dispatches/${encodeURIComponent(dispatchId)}/cancel`, {
    method: 'POST',
  }).finally(() => reportCache.invalidate('cutting', 'files'))
}
