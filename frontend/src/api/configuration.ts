import type { DatabaseConfigurationRequestWritable as DatabaseConfigurationRequest, DatabaseConfiguration as DatabaseConfigurationData, DatabasePreview, ConnectionTestRequestWritable as ConnectionTestRequest, WeldingConnectionRequestWritable as WeldingConnectionRequest } from './generated/types.gen'
import type { ConfigurationDiagnostics, ConnectionTestResult, DatabasePreviewRequest, DatabaseStatus, SaveResult } from '../types/configuration'
import type { ReadOptions } from '../types/api'
import { reportCache } from './reportCache.ts'
import { request } from './client.ts'

export function getReportCacheConfiguration(signal?: AbortSignal) {
  return request<import('./generated/types.gen').ReportCacheConfiguration>('/api/v1/database/report-cache', { signal })
}

export function saveReportCacheConfiguration(payload: import('./generated/types.gen').ReportCacheConfiguration, signal?: AbortSignal) {
  return request<SaveResult>('/api/v1/database/report-cache', {
    method: 'PUT', body: JSON.stringify(payload), signal,
  }).then(result => { reportCache.clear(); return result })
}

export function getDatabaseStatus() {
  return request<DatabaseStatus>('/api/v1/database/status')
}

export function getDatabaseConfiguration(lineId?: string) {
  return request<DatabaseConfigurationData>('/api/v1/database/configuration', { headers: lineId ? { 'X-Production-Line': lineId } : {} })
}

export function saveDatabaseConfiguration(payload: DatabaseConfigurationRequest, lineId?: string) {
  return request<SaveResult>('/api/v1/database/configuration', {
    method: 'PUT',
    headers: lineId ? { 'X-Production-Line': lineId } : {},
    body: JSON.stringify(payload),
  }).then((result) => {
    reportCache.clear()
    return result
  })
}

export function testDatabaseConnection(connection: ConnectionTestRequest, lineId?: string) {
  return request<ConnectionTestResult>('/api/v1/database/test-connection', {
    method: 'POST',
    headers: lineId ? { 'X-Production-Line': lineId } : {},
    body: JSON.stringify(connection),
  })
}

export function previewDatabaseDataset(filters: DatabasePreviewRequest) {
  return request<DatabasePreview>('/api/v1/database/preview', {
    method: 'POST',
    body: JSON.stringify(filters),
  })
}

export function testWeldingConnection(payload: WeldingConnectionRequest, lineId?: string) { return request<ConnectionTestResult>('/api/v1/database/welding/test-connection', { method: 'POST', headers: lineId ? { 'X-Production-Line': lineId } : {}, body: JSON.stringify(payload) }) }
export function saveWeldingConfiguration(payload: WeldingConnectionRequest, lineId?: string) {
  return request<SaveResult>('/api/v1/database/welding/configuration', { method: 'PUT', headers: lineId ? { 'X-Production-Line': lineId } : {}, body: JSON.stringify(payload) })
    .then(result => { reportCache.clear(); return result })
}

export function getConfigurationDiagnostics({ signal }: ReadOptions = {}) {
  return request<ConfigurationDiagnostics>('/api/v1/configuration/diagnostics', { signal })
}

export function getLlmConfiguration({ signal }: ReadOptions = {}) {
  return request<import('./generated/types.gen').LlmConfiguration>('/api/v1/configuration/llm', { signal })
}

export function saveLlmConfiguration(payload: import('./generated/types.gen').LlmConfigurationRequestWritable, { signal }: ReadOptions = {}) {
  return request<import('./generated/types.gen').LlmConfiguration>('/api/v1/configuration/llm', {
    method: 'PUT', body: JSON.stringify(payload), signal,
  })
}

export function listLlmModels(payload: import('./generated/types.gen').LlmCatalogRequestWritable, { signal }: ReadOptions = {}) {
  return request<import('./generated/types.gen').LlmModelCatalog>('/api/v1/configuration/llm/models', {
    method: 'POST', body: JSON.stringify(payload), signal,
  })
}

// Additional sources share generated contracts; no arbitrary query API is exposed.
export function listDatabaseSources() {
  return request<import('./generated/types.gen').ItemsDatabaseSourceView>('/api/v1/database/sources')
}
export function getDatabaseSource(id: string) {
  return request<import('./generated/types.gen').DatabaseSourceView>(`/api/v1/database/sources/${encodeURIComponent(id)}`)
}
export function saveDatabaseSource(payload: import('./generated/types.gen').DatabaseSourceRequestWritable, create: boolean) {
  return request<import('./generated/types.gen').DatabaseSourceView>(create ? '/api/v1/database/sources' : `/api/v1/database/sources/${encodeURIComponent(payload.id)}`, {
    method: create ? 'POST' : 'PUT', body: JSON.stringify(payload),
  }).then(result => { reportCache.clear(); return result })
}
export function setDatabaseSourceEnabled(id: string, enabled: boolean) {
  return request<import('./generated/types.gen').DatabaseSourceView>(`/api/v1/database/sources/${encodeURIComponent(id)}/enabled`, {
    method: 'PATCH', body: JSON.stringify({ enabled }),
  }).then(result => { reportCache.clear(); return result })
}
export function deleteDatabaseSource(id: string) {
  return request<import('./generated/types.gen').SourceDeleted>(`/api/v1/database/sources/${encodeURIComponent(id)}`, { method: 'DELETE' }).then(result => { reportCache.clear(); return result })
}
export function testDatabaseSource(payload: import('./generated/types.gen').DatabaseSourceRequestWritable) {
  return request<ConnectionTestResult>('/api/v1/database/sources/test-connection', { method: 'POST', body: JSON.stringify(payload) })
}

const magicBoxUrl = '/api/v1/configuration/magic-box'
type MagicBoxView = import('./generated/types.gen').MagicBoxView

export function getMagicBox(signal: AbortSignal) {
  return request<MagicBoxView>(magicBoxUrl, { signal })
}

export function saveMagicBox(payload: import('./generated/types.gen').MagicBoxUpdateWritable, signal: AbortSignal) {
  return request<MagicBoxView>(magicBoxUrl, { method: 'PUT', body: JSON.stringify(payload), signal })
    .then(result => { reportCache.invalidate('cutting:'); return result })
}

export function importMagicBox(revision: number, signal: AbortSignal) {
  return request<MagicBoxView>(`${magicBoxUrl}/import?revision=${revision}`, { method: 'POST', signal })
    .then(result => { reportCache.invalidate('cutting:'); return result })
}
