import type { RequestOptions } from '../types/api'
import { request } from './client'
import { getContextGeneration, getDeviceId } from '../state/deviceContext'
import { queryClient } from './queryClient'
import { reportCache } from './reportCache'

// After a write, a new read must not join a request started before that write.
let revision = 0

// Live lists and job status share concurrent reads only. Their next explicit
// read must see writes made by other operators, even on the same page.
export function queryRequest<T>(url: string, options: RequestOptions = {}): Promise<T> {
  const line = options.headers?.['X-Production-Line'] ?? getDeviceId()
  return reportCache.read(`${getContextGeneration()}:${revision}:${url}`, signal => request<T>(url, {
    ...options, signal, headers: { ...options.headers, 'X-Production-Line': line },
  }), { ttl: 0, signal: options.signal ?? undefined, cacheScope: line })
}

// Imperative callers run outside Vue setup. Never put request bodies into
// mutation keys or variables, and release completed operations immediately.
export async function mutateRequest<T>(url: string, options: RequestOptions): Promise<T> {
  const line = options.headers?.['X-Production-Line'] ?? getDeviceId()
  const cache = queryClient.getMutationCache()
  const mutation = cache.build<T, Error, void, unknown>(queryClient, {
    mutationKey: [options.method, line, url.split('?')[0]],
    mutationFn: () => {
      if (!cache.getAll().some(item => item.mutationId === mutation.mutationId)) throw new DOMException('会话已切换', 'AbortError')
      options.signal?.throwIfAborted()
      return request<T>(url, { ...options, headers: { ...options.headers, 'X-Production-Line': line } })
    },
  })
  try {
    return await mutation.execute(undefined)
  } finally {
    revision++
    cache.remove(mutation)
  }
}
