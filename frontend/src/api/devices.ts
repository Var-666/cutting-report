import type { DeviceCatalog } from '../types/devices'
import type { EditableLineCatalog, ProductionLineCatalog } from './generated/types.gen'
import { request } from './client.ts'

export function getDeviceCatalog() { return request<DeviceCatalog>('/api/v1/devices') }
export function getProductionLines() { return request<EditableLineCatalog>('/api/v1/production-lines') }

export function saveProductionLines(catalog: ProductionLineCatalog, revision: number) {
  return request<EditableLineCatalog>(`/api/v1/production-lines?expected_revision=${revision}`, {
    method: 'PUT', body: JSON.stringify(catalog),
  })
}
