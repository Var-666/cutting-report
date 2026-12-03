import type { ApiError } from '../types/api'
import { throwIfAborted } from '../utils/abort'
import { toError } from '../utils/errors'
import { reportCache, REPORT_VIEW_CACHE_TTL } from './reportCache'
import { getDeviceId } from './deviceContext'

export type ReportReadMode = 'read' | 'reload' | 'refresh' | 'poll'
export interface ReportReadOptions {
  signal?: AbortSignal
  mode?: ReportReadMode
  cacheScope?: string
  onPreparing?: () => void
}
export const REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL = 300_000
export const REPORT_ANALYSIS_RESULT_CHECK_INTERVAL = 10_000
export const REPORT_POLL_INTERVAL = 5000
export const REPORT_POLL_LIMIT = 75
const RETRYABLE_CAPACITY_ERRORS = new Set(['queue_full', 'queue_timeout', 'snapshot_queue_full'])

export function reportIsRefreshing(value: unknown): boolean {
  if (!value || typeof value !== 'object' || !('meta' in value)) return false
  const meta = value.meta
  if (!meta || typeof meta !== 'object' || !('report_data' in meta)) return false
  const state = meta.report_data
  return Boolean(state && typeof state === 'object' && 'refreshing' in state && state.refreshing)
}

export async function pollReportUpdates<T>(initial: T, load: () => Promise<T>, update: (value: T) => void,
  signal?: AbortSignal): Promise<void> {
  let value = initial
  for (let attempt = 0; reportIsRefreshing(value); attempt++) {
    if (attempt >= REPORT_POLL_LIMIT) throw new Error('后台仍在处理，已停止自动检查，请手动刷新。')
    await waitForReportPoll(signal)
    value = await load()
    throwIfAborted(signal)
    update(value)
  }
}

export function waitForReportPoll(signal?: AbortSignal, delay = REPORT_POLL_INTERVAL): Promise<void> {
  throwIfAborted(signal)
  return new Promise((resolve, reject) => {
    const cancel = () => { clearTimeout(timer); signal?.removeEventListener('abort', cancel); reject(new DOMException('请求已取消', 'AbortError')) }
    const timer = setTimeout(() => { signal?.removeEventListener('abort', cancel); resolve() }, delay)
    signal?.addEventListener('abort', cancel, { once: true })
    if (signal?.aborted) cancel()
  })
}

export function readReport<T>(key: string, load: (signal: AbortSignal, refresh: boolean, scope: string) => Promise<T>,
  { signal, mode = 'read', cacheScope, onPreparing }: ReportReadOptions = {}): Promise<T> {
  const scope = cacheScope ?? getDeviceId()
  return reportCache.read(key, async (sharedSignal, markPreparing) => {
    let refresh = mode === 'refresh'
    let preparationChecks = 0
    let capacityRetries = 0
    for (;;) {
      throwIfAborted(sharedSignal)
      try { return await load(sharedSignal, refresh, scope) }
      catch (caught) {
        throwIfAborted(sharedSignal)
        const error: ApiError = toError(caught)
        if (error.status !== 503) throw error
        if (error.code && RETRYABLE_CAPACITY_ERRORS.has(error.code) && capacityRetries < 2) {
          capacityRetries++
          await waitForReportPoll(sharedSignal, Math.min(10_000, Math.max(REPORT_POLL_INTERVAL, error.retryAfterMs || 0)))
          continue
        }
        if (error.code !== 'snapshot_refresh_busy' || preparationChecks >= REPORT_POLL_LIMIT) throw error
        preparationChecks++
        refresh = false
        markPreparing()
        await waitForReportPoll(sharedSignal)
      }
    }
  }, { signal, force: mode !== 'read', cacheScope: scope, ttl: REPORT_VIEW_CACHE_TTL, onPreparing })
}
