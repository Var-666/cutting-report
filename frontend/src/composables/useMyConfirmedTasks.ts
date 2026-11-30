import { reportAsyncError } from '../api/browserObservations.ts'
import type { MyConfirmedTasks } from '../api/generated/types.gen'
import { computed, ref, shallowRef } from 'vue'
import { listMyConfirmedTasks } from '../api/cutting'
import { reportToday } from '../api/reportDates'
import { toError } from '../utils/errors'

export function useMyConfirmedTasks() {
  const today = reportToday()
  const period = ref({ startDate: today, endDate: today })
  const result = ref<MyConfirmedTasks | null>(null)
  const pending = shallowRef<'foreground' | 'background' | null>(null)
  const loading = computed(() => pending.value !== null)
  const foregroundLoading = computed(() => pending.value === 'foreground')
  const error = ref('')
  const pageSize = 10
  let controller: AbortController | null = null
  let active = true

  async function load(page = result.value?.page || 1, { silent = false } = {}) {
    if (!active || (silent && loading.value)) return
    controller?.abort()
    const request = new AbortController()
    controller = request
    const isCurrent = () => controller === request && !request.signal.aborted
    pending.value = silent ? 'background' : 'foreground'
    error.value = ''
    const query = { start_date: period.value.startDate, end_date: period.value.endDate, page, page_size: pageSize }
    try {
      let data = await listMyConfirmedTasks(query, { signal: request.signal })
      if (!isCurrent()) return
      const lastPage = Math.max(1, Math.ceil(data.total / pageSize))
      if (page > lastPage) data = await listMyConfirmedTasks({ ...query, page: lastPage }, { signal: request.signal })
      if (isCurrent()) result.value = data
    } catch (caught) {
      const exception = toError(caught)
      if (exception.name !== 'AbortError' && isCurrent()) error.value = exception.message
    } finally {
      if (controller === request) {
        pending.value = null
        controller = null
      }
    }
  }

  async function applyPeriod(value: { startDate: string; endDate: string }) {
    period.value = { startDate: value.startDate, endDate: value.endDate }
    result.value = null
    await load(1)
  }

  function pause() {
    active = false
    controller?.abort()
    controller = null
    pending.value = null
  }

  function activate() {
    if (active) return
    active = true
    load().catch(reportAsyncError)
  }

  return { period, result, loading, foregroundLoading, error, load, applyPeriod, pause, activate }
}
