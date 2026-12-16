import { queryRequest, mutateRequest } from './serverRequests'
import type { DeviceCatalog } from '../types/devices'
import type { EditableLineCatalog, ProductionLineCatalog } from './generated/types.gen'

export function getDeviceCatalog() { return queryRequest<DeviceCatalog>('/api/v1/devices') }
export function getProductionLines() { return queryRequest<EditableLineCatalog>('/api/v1/production-lines') }

export function saveProductionLines(catalog: ProductionLineCatalog, revision: number) {
  return mutateRequest<EditableLineCatalog>(`/api/v1/production-lines?expected_revision=${revision}`, {
    method: 'PUT', body: JSON.stringify(catalog),
  })
}
