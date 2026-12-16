import { request } from './client'
import { queryRequest, mutateRequest } from './serverRequests'
import type { Items } from '../types/api'
import type { Authentication, AuthStatus, BootstrapRequest, HrPerson, LoginRequest, User } from '../types/auth'

export function getAuthStatus() {
  return queryRequest<AuthStatus>('/api/v1/auth/status')
}

export function bootstrapAccount(payload: BootstrapRequest) {
  return mutateRequest<Authentication>('/api/v1/auth/bootstrap', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function loginAccount(payload: LoginRequest) {
  return mutateRequest<Authentication>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function logoutAccount() {
  return mutateRequest<{ logged_out: boolean }>('/api/v1/auth/logout', { method: 'POST' })
}

export function listUserAccounts(signal: AbortSignal) {
  return request<Items<User>>('/api/v1/auth/users', { signal })
}

export function searchHrPeople(query: string, signal?: AbortSignal) {
  return request<Items<HrPerson>>(`/api/v1/auth/hr-directory?${new URLSearchParams({ query })}`, { signal })
}

export function listAdminAccounts(signal?: AbortSignal) {
  return request<Items<User>>('/api/v1/auth/admins', { signal })
}

export function grantAdminAccess(externalId: string, currentPassword: string) {
  return mutateRequest<User>('/api/v1/auth/admins', {
    method: 'POST',
    body: JSON.stringify({ external_id: externalId, current_password: currentPassword }),
  })
}

export function revokeAdminAccess(userId: string, currentPassword: string) {
  return mutateRequest<User>(`/api/v1/auth/admins/${encodeURIComponent(userId)}/revoke`, {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword }),
  })
}
