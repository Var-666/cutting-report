import { request } from './client'
import { queryRequest } from './serverRequests'
import type { UsageReport } from '../types/usage'
import type { SystemHealth } from '../types/system'
import type { ReadOptions } from '../types/api'

export function getSystemHealth() {
  return queryRequest<SystemHealth>('/api/v1/health')
}

export function getLlmUsageReport({ startDate, endDate, granularity = 'day', scene = '' }: { startDate: string; endDate: string; granularity?: string; scene?: string }, { signal }: ReadOptions = {}) {
  const query = new URLSearchParams({ start_date: startDate, end_date: endDate, granularity, scene })
  return request<UsageReport>(`/api/v1/llm-usage/report?${query}`, { signal })
}
