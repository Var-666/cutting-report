import type { ReportDefinition } from '../types/reports'
import type { Items } from '../types/api'
import { request } from './client.ts'

export function listPublishedDefinitions() {
  return request<Items<ReportDefinition>>('/api/v1/designer/published-definitions')
}
