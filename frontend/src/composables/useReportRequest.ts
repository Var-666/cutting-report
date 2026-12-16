import { computed, ref } from 'vue'
import { toError } from '../utils/errors'

// A submitted period can span multiple queries, chart updates and URL changes.
// Keep its signal alive after first paint so a new period also stops polling.
export function useReportRequest() {
  const pendingRange = ref<string | null>(null)
  const loading = computed(() => pendingRange.value !== null)
  const error = ref('')
  let controller: AbortController | undefined

  function cancelReportRequest() {
    controller?.abort()
    controller = undefined
    pendingRange.value = null
  }

  async function run(range: string, submit: (signal: AbortSignal) => Promise<void>) {
    cancelReportRequest()
    controller = new AbortController()
    const { signal } = controller
    pendingRange.value = range
    error.value = ''
    try {
      await submit(signal)
    } catch (caught) {
      const failure = toError(caught)
      if (!signal.aborted && failure.name !== 'AbortError') error.value = failure.message
    } finally {
      if (!signal.aborted) pendingRange.value = null
    }
  }

  return { run, cancelReportRequest, pendingRange, loading, error }
}
