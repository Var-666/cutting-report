import { waitWithSignal } from '../utils/abort'
import { toError } from '../utils/errors'
import { hashKey, isCancelledError, QueryObserver } from '@tanstack/vue-query'
import { reportAsyncError } from './browserObservations'
import { sessionError } from './client'
import { createQueryClient, queryClient } from './queryClient'
import { getDeviceId } from './deviceContext.ts'
export const REPORT_VIEW_CACHE_TTL = 5 * 60 * 1000

interface CacheOptions<T> { onCached?: (data: T) => void; ttl?: number; force?: boolean; signal?: AbortSignal; cacheScope?: string; onPreparing?: () => void }

export function preview<T>(data: T): T {
  if (!data || typeof data !== 'object') return data
  const copy = { ...data }
  if ('snapshot' in copy && copy.snapshot && typeof copy.snapshot === 'object') {
    Object.assign(copy, { snapshot: { ...copy.snapshot, stale: true } })
  }
  if ('meta' in copy && copy.meta && typeof copy.meta === 'object' && 'report_data' in copy.meta && copy.meta.report_data) {
    Object.assign(copy, { meta: { ...copy.meta, report_data: { ...copy.meta.report_data, stale: true } } })
  }
  return copy
}

function cacheLifetime(data: unknown, ttl: number, now: number) {
  if (!data || typeof data !== 'object') return ttl
  const root = data as Record<string, unknown>
  if (root.syncing) return 0
  const meta = root.meta && typeof root.meta === 'object' ? root.meta as Record<string, unknown> : undefined
  const report = meta?.report_data ?? root.snapshot
  if (!report || typeof report !== 'object') return ttl
  const state = report as Record<string, unknown>
  if (state.stale || state.refreshing || state.refresh_failed || state.preparing) return 0
  const expires = typeof state.expires_at === 'string' ? Date.parse(state.expires_at) : NaN
  return Number.isFinite(expires) ? Math.max(0, Math.min(ttl, expires - now)) : ttl
}

// Shared only by subscribers of the same TanStack fetch. Preparation is a
// server-specific intermediate state, independent of the query's fetch status.
class ReportFetch {
  signal?: AbortSignal
  preparing = false
  readonly listeners = new Set<() => void>()
  constructor(readonly force: boolean) {}
  prepare() {
    if (this.preparing) return
    this.preparing = true
    for (const notify of this.listeners) notify()
    this.listeners.clear()
  }
}

export type ReportKey = string | readonly string[]
export interface Snapshot<T> { value: T; ttl: number }
export function snapshotKey(key: ReportKey, scope: string, ttl = REPORT_VIEW_CACHE_TTL) {
  return [ttl === 0 ? 'live' : 'report', ...(typeof key === 'string' ? [key] : key), { scope }]
}

export function snapshotLifetime({ state }: { state: { data?: Snapshot<unknown>; dataUpdatedAt: number } }) {
  return state.data ? cacheLifetime(state.data.value, state.data.ttl, state.dataUpdatedAt) : 0
}

const aborted = () => new DOMException('请求已取消', 'AbortError')

export function createReportCache({ limit = 128, scope = () => '', client = createQueryClient() }:
  { limit?: number; scope?: () => string; client?: typeof queryClient } = {}) {
  const cache = client.getQueryCache()
  cache.subscribe(({ type, query }) => {
    if (type !== 'observerRemoved' || query.queryKey[0] !== 'report' || query.getObserversCount()) return
    if (cache.getAll().length <= limit) return
    const idle = cache.findAll({ queryKey: ['report'], predicate: entry => !entry.getObserversCount() })
    for (const entry of idle.slice(0, Math.max(0, idle.length - limit))) cache.remove(entry)
  })

  function invalidate(...prefix: string[]) {
    const queryKey = ['report', ...prefix]
    // A read that predates the write must not publish a fresh result afterwards.
    client.cancelQueries({ queryKey, fetchStatus: 'fetching' }).catch(reportAsyncError)
    client.invalidateQueries({ queryKey, refetchType: 'none' }).catch(reportAsyncError)
  }

  async function read<T>(key: ReportKey, loader: (signal: AbortSignal, markPreparing: () => void) => Promise<T>,
    { ttl = 30000, force = false, signal, cacheScope, onPreparing, onCached }: CacheOptions<T> = {}): Promise<T> {
    if (signal?.aborted) return Promise.reject(aborted())
    const queryKey = snapshotKey(key, cacheScope ?? scope(), ttl)
    const prior = cache.get<Snapshot<T>>(hashKey(queryKey))
    if (!force && onCached && prior?.state.data) {
      const lifetime = snapshotLifetime(prior)
      if (lifetime && prior.isStaleByTime(lifetime) && !prior.isStaleByTime(lifetime + ttl)) onCached(preview(prior.state.data.value))
    }
    const pending = prior?.state.fetchStatus === 'fetching' && prior.meta?.reportFetch
    const joining = pending instanceof ReportFetch && (!force || pending.force)
    if (force && prior?.state.fetchStatus === 'fetching' && !joining) client.cancelQueries({ queryKey, exact: true }).catch(reportAsyncError)
    const fetch = joining ? pending : new ReportFetch(force)
    // Keep one subscriber per caller, including warmups that outlive a page.
    const options = { queryKey, gcTime: ttl * 2, meta: { reportFetch: fetch } }
    const observer = new QueryObserver(client, { ...options, enabled: false })
    const unsubscribe = observer.subscribe(() => {})
    const result = client.query<Snapshot<T>, Error, T>({
      ...options, staleTime: force ? 0 : snapshotLifetime,
      queryFn: async ({ signal: shared }) => {
        fetch.signal = shared
        return { value: await loader(shared, () => fetch.prepare()), ttl }
      },
      select: data => data.value,
    })
    if (onPreparing) {
      if (fetch.preparing) onPreparing()
      else fetch.listeners.add(onPreparing)
    }
    const release = () => {
      if (onPreparing) fetch.listeners.delete(onPreparing)
      unsubscribe()
    }
    try {
      return await (signal ? waitWithSignal(result, signal, release) : result)
    } catch (error) {
      if (isCancelledError(error)) throw (fetch.signal && sessionError(fetch.signal)) ?? aborted()
      if (error instanceof DOMException) throw error
      throw toError(error)
    } finally {
      release()
      const entry = observer.getCurrentQuery()
      if (!entry.getObserversCount() && (!ttl || !entry.state.data) && Object.is(cache.get(entry.queryHash), entry)) cache.remove(entry)
    }
  }

  return { read, invalidate, clear: () => client.removeQueries({ queryKey: ['report'] }) }
}

export const reportCache = createReportCache({ scope: getDeviceId, client: queryClient })
