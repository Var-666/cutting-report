import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import { getDeviceId } from '../state/deviceContext'
import { reportAsyncError } from '../api/browserObservations.ts'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { listMyConfirmedTasks } from '../api/cutting'
import { reportToday } from '../api/reportDates'

export function useMyConfirmedTasks() {
  const today = reportToday()
  const period = ref({ startDate: today, endDate: today })
  const pageSize = 10
  const queryKey = ['my-confirmed-tasks', getDeviceId()]
  let active = true
  let target = 1
  const background = ref(false)
  const { data, isFetching: loading, error: failure, refetch } = useQuery({
    queryKey, enabled: false,
    queryFn: async ({ signal }) => {
      const range = period.value
      const query = { start_date: range.startDate, end_date: range.endDate, page: target, page_size: pageSize }
      let rows = await listMyConfirmedTasks(query, { signal })
      signal.throwIfAborted()
      const lastPage = Math.max(1, Math.ceil(rows.total / pageSize))
      if (query.page > lastPage) rows = await listMyConfirmedTasks({ ...query, page: lastPage }, { signal })
      return rows
    },
  }, queryClient)
  onScopeDispose(() => queryClient.removeQueries({ queryKey, exact: true }))
  const result = computed(() => data.value ?? null)
  const foregroundLoading = computed(() => loading.value && !background.value)
  const error = ref('')
  watch(failure, cause => {
    if (cause && cause.name !== 'AbortError') error.value = cause.message
  })

  function cancel() {
    queryClient.cancelQueries({ queryKey, exact: true }).catch(reportAsyncError)
  }

  async function load(page = result.value?.page || 1, { silent = false } = {}) {
    if (!active || (silent && loading.value)) return
    cancel()
    error.value = ''
    background.value = silent
    target = page
    await refetch()
  }

  async function applyPeriod(value: { startDate: string; endDate: string }) {
    queryClient.resetQueries({ queryKey, exact: true }).catch(reportAsyncError)
    period.value = { startDate: value.startDate, endDate: value.endDate }
    await load(1)
  }

  function pause() {
    active = false
    cancel()
  }

  function activate() {
    if (active) return
    active = true
    load().catch(reportAsyncError)
  }

  return { period, result, loading, foregroundLoading, error, load, applyPeriod, pause, activate }
}
