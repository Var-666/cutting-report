import { useQuery } from '@tanstack/vue-query'
import { computed, shallowRef, watch, type ComputedRef } from 'vue'
import { queryClient } from '../api/queryClient'
import { preview, REPORT_VIEW_CACHE_TTL, snapshotKey, snapshotLifetime, type Snapshot } from '../api/reportCache'
import { type ReportSource, reportIsRefreshing, reportLoader, REPORT_POLL_INTERVAL, REPORT_POLL_LIMIT } from '../api/reportRequests'

export function useReportSeries<T>(source: () => ReportSource<T>, revision: () => number, active: () => boolean, interval?: ((value: T) => number | false) | ComputedRef<number | false>) {
  const series = computed(source)
  let refresh = false
  const polls = shallowRef(0)
  const key = computed(() => snapshotKey(series.value.key, series.value.lineId))
  watch([key, active], () => { polls.value = 0; refresh = false })
  const { data, error, isFetching, isStale, refetch } = useQuery({
    queryKey: key, shallow: true, enabled: active, staleTime: snapshotLifetime, gcTime: REPORT_VIEW_CACHE_TTL * 2,
    queryFn: async ({ signal }): Promise<Snapshot<T>> => {
      const { source, lineId } = series.value
      const load = reportLoader<T>(source, lineId, refresh)
      refresh = false
      const value = await load(signal)
      if (!signal.aborted) polls.value = reportIsRefreshing(value) ? polls.value + 1 : 0
      return { value, ttl: REPORT_VIEW_CACHE_TTL }
    },
    refetchInterval: typeof interval === 'object' ? interval : query => {
      const value = query.state.data?.value
      if (!value || query.state.status !== 'success') return false
      if (reportIsRefreshing(value)) return polls.value <= REPORT_POLL_LIMIT ? REPORT_POLL_INTERVAL : false
      return interval?.(value) ?? false
    },
    refetchIntervalInBackground: computed(() => polls.value > 0),
  }, queryClient)
  async function retry() {
    if (!active()) return
    polls.value = 0
    if (isFetching.value) await queryClient.cancelQueries({ queryKey: key.value, exact: true })
    if (!active()) return
    refresh = true
    return refetch()
  }
  watch(revision, retry)
  watch(active, enabled => {
    if (!enabled) return queryClient.cancelQueries({ queryKey: key.value, exact: true, predicate: q => q.getObserversCount() === 1 })
  })
  return {
    data: computed(() => data.value && isStale.value && isFetching.value ? preview(data.value.value) : data.value?.value),
    loading: isFetching, isStale, retry, refetch,
    error: computed(() => error.value?.message ?? (polls.value > REPORT_POLL_LIMIT && reportIsRefreshing(data.value?.value) ? '报表更新超时，请重试。' : '')),
  }
}
