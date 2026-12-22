import type { AccessAudit, AccessCatalog, AccessRole, AssignmentWritable, AuthUser,
  ChangeRole, DeletedRole, RemoveRole, SaveRole } from './generated/types.gen'
import type { Page } from '../types/api'
import { mutateRequest, queryRequest } from './serverRequests'

const base = '/api/v1/auth/access'
export const getAccessCatalog = (signal?: AbortSignal) => queryRequest<AccessCatalog>(base + '/roles', { signal })
export const getAccessAudits = (page = 1, pageSize = 20, signal?: AbortSignal) =>
  queryRequest<Page<AccessAudit>>(`${base}/audits?page=${page}&page_size=${pageSize}`, { signal })

export function createAccessRole(payload: SaveRole) {
  return mutateRequest<AccessRole>(base + '/roles', { method: 'POST', body: JSON.stringify(payload) })
}
export function updateAccessRole(id: string, payload: ChangeRole) {
  return mutateRequest<AccessRole>(base + '/roles/' + encodeURIComponent(id), { method: 'PUT', body: JSON.stringify(payload) })
}
export function deleteAccessRole(id: string, payload: RemoveRole) {
  return mutateRequest<DeletedRole>(base + '/roles/' + encodeURIComponent(id), { method: 'DELETE', body: JSON.stringify(payload) })
}
export function assignAccessRole(payload: AssignmentWritable) {
  return mutateRequest<AuthUser>(base + '/assignment', { method: 'PUT', body: JSON.stringify(payload) })
}
