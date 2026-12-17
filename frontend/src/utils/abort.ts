export const abortError = () => new DOMException('请求已取消', 'AbortError')

export function throwIfAborted(signal?: AbortSignal | null) {
  if (signal?.aborted) throw abortError()
}

// A cancelled subscriber must settle even if the underlying transport is still running.
export function waitWithSignal<T>(result: Promise<T>, signal?: AbortSignal, release?: () => void) {
  if (!signal) return result
  let cancel: () => void
  const cancelled = new Promise<never>((_, reject) => {
    cancel = () => {
      release?.()
      reject(abortError())
    }
    if (signal.aborted) cancel()
    else signal.addEventListener('abort', cancel, { once: true })
  })
  return Promise.race([result, cancelled]).finally(() => signal.removeEventListener('abort', cancel))
}
