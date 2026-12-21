import type { ApiError, ApiResponse, RequestOptions } from '../types/api'
import { getDeviceId } from '../state/deviceContext.ts'
import { createRequestCancellation } from './requestCancellation.ts'
import { notifySessionExpired } from './sessionExpiry.ts'

// Clearing the session cancels the query that detected expiry too. Preserve
// its original HTTP error without exposing it to unrelated cancelled callers.
const expiredRequests = new WeakMap<AbortSignal, ApiError>()
export const sessionError = (signal: AbortSignal) => expiredRequests.get(signal)

const DEFAULT_HEADERS = { 'Content-Type': 'application/json' }

function deviceUrl(url: string, deviceId: string) {
  if (!/^\/api\/v1\/(workshop|leadership-report|equipment-report|energy-report|analysis|options|projects|ships|reports|alarms)(?:[/?]|$)|^\/api\/v1\/database\/preview(?:[?]|$)/.test(url)) return url
  const [path, query = ''] = url.split('?')
  const values = new URLSearchParams(query)
  if (!values.has('device_id')) {
    if (!deviceId) throw new Error('设备目录尚未加载，请稍后重试')
    values.set('device_id', deviceId)
  }
  return `${path}?${values}`
}

export function request(url: string, options: RequestOptions & { responseType: 'blob' }): Promise<{ blob: Blob; headers: Headers }>
export function request<T = unknown>(url: string, options?: RequestOptions): Promise<T>
export async function request<T = unknown>(url: string, options: RequestOptions = {}): Promise<T | { blob: Blob; headers: Headers }> {
  const lineId = options.headers?.['X-Production-Line'] ?? getDeviceId()
  url = deviceUrl(url, lineId)
  const cancellation = createRequestCancellation(options.signal)
  try {
    const response = await fetch(url, {
      ...options,
      credentials: 'same-origin',
      headers: {
        ...DEFAULT_HEADERS,
        ...(lineId ? { 'X-Production-Line': lineId } : {}),
        ...(options.headers || {}),
        ...cancellation.headers,
      },
    })
    const reportCode = response.headers.get('X-Report-Error') || response.headers.get('X-Welding-Error')
      || response.headers.get('X-Workload-Error') || response.headers.get('X-SQL-Resource-Error')
    if (options.responseType === 'blob' && response.ok) return { blob: await response.blob(), headers: response.headers }
    let payload: ApiResponse<T> | null
    try {
      payload = await response.json()
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') throw error
      payload = null
    }
    if (!response.ok || !payload || payload.success === false) {
      const message = payload
        ? payload.error?.message || payload.detail || '请求失败，请稍后重试'
        : '服务器返回了无法识别的响应'
      const error: ApiError = new Error(message)
      error.status = response.status
      const code = reportCode
      if (code) error.code = code
      const retryAfter = Number(response.headers.get('Retry-After'))
      if (Number.isFinite(retryAfter) && retryAfter > 0) error.retryAfterMs = retryAfter * 1000
      if (response.status === 401 && response.headers.get('X-Session-Expired') === '1') {
        if (options.signal) expiredRequests.set(options.signal, error)
        await notifySessionExpired().catch(() => undefined)
      }
      throw error
    }
    return payload.data
  } finally {
    cancellation.dispose()
  }
}
