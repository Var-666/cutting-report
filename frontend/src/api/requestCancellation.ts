export function randomRequestId() {
  // getRandomValues is available on the HTTP intranet.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
}

export function createRequestCancellation(
  signal?: AbortSignal | null,
  {
    fetchImpl = globalThis.fetch,
    createId = randomRequestId,
  }: { fetchImpl?: typeof fetch; createId?: () => string } = {},
) {
  if (!signal) {
    return { headers: {} as Record<string, string>, dispose() {} }
  }

  const requestId = `web_${createId()}`.replace(/[^A-Za-z0-9._:-]/g, '')

  function cancelServerRequest() {
    try {
      fetchImpl(`/api/v1/requests/${encodeURIComponent(requestId)}/cancel`, {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        headers: { 'Content-Type': 'application/json' },
      }).catch(() => {})
    } catch {
      // Server cancellation is best-effort once the original request is aborted.
    }
  }

  if (signal.aborted) cancelServerRequest()
  else signal.addEventListener('abort', cancelServerRequest, { once: true })

  return {
    headers: { 'X-Request-ID': requestId },
    requestId,
    dispose() {
      signal.removeEventListener('abort', cancelServerRequest)
    },
  }
}
