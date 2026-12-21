import { QueryObserver } from '@tanstack/vue-query'
import { queryClient } from './queryClient'
import { request } from './client'
import type { ApiError } from '../types/api'
import { throwIfAborted, waitWithSignal } from '../utils/abort'
import { toError } from '../utils/errors'
import { reportCache, REPORT_VIEW_CACHE_TTL, snapshotKey, snapshotLifetime, type Snapshot, type ReportKey } from './reportCache'
import { getDeviceId } from '../state/deviceContext'

export type ReportReadMode = 'read' | 'reload' | 'refresh' | 'poll'
export interface ReportReadOptions {
  signal?: AbortSignal
  force?: boolean
  mode?: ReportReadMode
  cacheScope?: string
  onPreparing?: () => void
}
export interface ReportViewOptions<T> extends ReportReadOptions {
  onCached?: (data: T) => void
}
export const REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL = 300_000
export const REPORT_ANALYSIS_RESULT_CHECK_INTERVAL = 10_000
export const REPORT_POLL_INTERVAL = 5000
export const REPORT_POLL_LIMIT = 75
// Give quick cold queries two chances to finish within the first two worker ticks.
const PREPARATION_DELAYS = [1000, 1000, 2000, 4000]
const RETRYABLE_CAPACITY_ERRORS = new Set(['queue_full', 'queue_timeout', 'snapshot_queue_full'])

export function reportIsRefreshing(value: unknown): boolean {
  if (!value || typeof value !== 'object' || !('meta' in value)) return false
  const meta = value.meta
  if (!meta || typeof meta !== 'object' || !('report_data' in meta)) return false
  const state = meta.report_data
  return Boolean(state && typeof state === 'object' && 'refreshing' in state && state.refreshing)
}

export interface ReportSource<T> {
  key: string[]
  source: Source<T>
  lineId: string
}

// Imperative screens commit several results together. Observe their existing
// snapshot only while the server is preparing another version.
export async function pollReportUpdates<T>(initial: T, descriptor: ReportSource<T>, update: (value: T) => void,
  signal: AbortSignal, pending: (value: T) => boolean = reportIsRefreshing, budget = REPORT_POLL_LIMIT): Promise<void> {
  if (!pending(initial) || signal.aborted || !budget) return
  const { key, lineId, source } = descriptor
  const load = reportLoader(source, lineId)
  const observer = new QueryObserver<Snapshot<T>>(queryClient, {
    queryKey: snapshotKey(key, lineId), staleTime: snapshotLifetime, gcTime: REPORT_VIEW_CACHE_TTL * 2,
    initialData: { value: initial, ttl: REPORT_VIEW_CACHE_TTL },
    refetchOnMount: false, refetchInterval: REPORT_POLL_INTERVAL, refetchIntervalInBackground: true,
    queryFn: async ({ signal }) => ({ value: await load(signal), ttl: REPORT_VIEW_CACHE_TTL }),
  })
  return new Promise<void>((resolve, reject) => {
    function stop(error?: unknown) {
      signal.removeEventListener('abort', cancel)
      unsubscribe()
      if (error) reject(error)
      else resolve()
    }
    const cancel = () => stop()
    const unsubscribe = observer.subscribe(result => {
      if (result.isFetching || signal.aborted) return
      if (result.isError) return stop(result.error)
      if (!result.data) return
      const value = result.data.value
      try {
        update(value)
        if (!pending(value)) stop()
        else if (--budget === 0) stop(new Error('报表更新超时，请重试。'))
      } catch (error) { stop(error) }
    })
    signal.addEventListener('abort', cancel, { once: true })
  })
}

export function waitForReportPoll(signal?: AbortSignal, delay = REPORT_POLL_INTERVAL): Promise<void> {
  throwIfAborted(signal)
  let timer: ReturnType<typeof setTimeout>
  const waiting = new Promise<void>(resolve => { timer = setTimeout(resolve, delay) })
  return waitWithSignal(waiting, signal, () => clearTimeout(timer))
}

type Source<T> = string | ((signal: AbortSignal, refresh: boolean, scope: string) => Promise<T>)

export function readReport<T>(key: ReportKey, source: Source<T>,
  { signal, force, mode = force ? 'refresh' : 'read', cacheScope = getDeviceId(), onPreparing, onCached }: ReportViewOptions<T> = {}): Promise<T> {
  return reportCache.read(key, reportLoader(source, cacheScope, mode === 'refresh'),
    { signal, force: mode !== 'read', cacheScope, ttl: REPORT_VIEW_CACHE_TTL, onPreparing, onCached })
}

export function reportLoader<T>(source: Source<T>, scope: string, refresh = false) {
  return async (sharedSignal: AbortSignal, markPreparing?: () => void) => {
    let preparationChecks = 0
    let capacityRetries = 0
    for (;;) {
      throwIfAborted(sharedSignal)
      try {
        if (typeof source === 'function') return await source(sharedSignal, refresh, scope)
        const url = refresh ? source + (source.includes('?') ? '&' : '?') + 'refresh=true' : source
        return await request<T>(url, { signal: sharedSignal, headers: { 'X-Production-Line': scope } })
      } catch (caught) {
        throwIfAborted(sharedSignal)
        const error: ApiError = toError(caught)
        if (error.status !== 503) throw error
        if (error.code && RETRYABLE_CAPACITY_ERRORS.has(error.code) && capacityRetries < 2) {
          capacityRetries++
          await waitForReportPoll(sharedSignal, Math.min(10_000, Math.max(REPORT_POLL_INTERVAL, error.retryAfterMs || 0)))
          continue
        }
        if (error.code !== 'snapshot_refresh_busy') throw error
        if (preparationChecks >= REPORT_POLL_LIMIT) {
          error.message = '报表读取超时，请重试。'
          throw error
        }
        const backoff = PREPARATION_DELAYS[preparationChecks] ?? REPORT_POLL_INTERVAL
        const delay = Math.min(REPORT_POLL_INTERVAL, Math.max(backoff, error.retryAfterMs ?? REPORT_POLL_INTERVAL))
        preparationChecks++
        refresh = false
        markPreparing?.()
        await waitForReportPoll(sharedSignal, delay)
      }
    }
  }
}
