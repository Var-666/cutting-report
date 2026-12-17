import { computed, ref, type Ref } from 'vue'
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'
import { mergeOwnedQuery, queryChoice, sameRouteQuery } from '../utils/reportRouteState'
import { toError } from '../utils/errors'

// A submitted period can span multiple queries, chart updates and URL changes.
// Keep its signal alive after first paint so a new period also stops polling.
export function useReportRequest({ route, router, pageActive, start, end, charts }: {
  route: RouteLocationNormalizedLoaded
  router: Router
  pageActive: Ref<boolean>
  start: string
  end: string
  charts: string[]
}) {
  const periodStart = ref(start)
  const periodEnd = ref(end)
  const appliedPeriodStart = ref(start)
  const appliedPeriodEnd = ref(end)
  const rangeQueryApplied = ref(false)
  const dateQueryDirty = computed(() => (
    periodStart.value !== appliedPeriodStart.value || periodEnd.value !== appliedPeriodEnd.value
  ))
  const routeChart = () => queryChoice(route.query.chart, charts, 'bar_line')
  const chartType = ref(routeChart())
  const chartQuery = computed(() => chartType.value === 'bar_line' ? '' : chartType.value)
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

  function requestedPeriod(useApplied: boolean) {
    const start = useApplied ? appliedPeriodStart.value : periodStart.value
    const end = useApplied ? appliedPeriodEnd.value : periodEnd.value
    if (!start || !end) return
    if (end < start) {
      error.value = '结束日期不能早于开始日期'
      return
    }
    return { start, end }
  }

  function routeStateQuery() {
    return mergeOwnedQuery(route.query, ['start', 'end', 'chart'], {
      start: rangeQueryApplied.value ? appliedPeriodStart.value : '',
      end: rangeQueryApplied.value ? appliedPeriodEnd.value : '',
      chart: chartQuery.value,
    })
  }

  async function syncRouteState() {
    const query = routeStateQuery()
    if (!sameRouteQuery(query, route.query)) await router.push({ query })
  }

  async function changeChartType(value: string) {
    chartType.value = value
    const query = mergeOwnedQuery(route.query, ['chart'], { chart: chartQuery.value })
    if (pageActive.value && !sameRouteQuery(query, route.query)) await router.push({ query })
  }

  function restoreRange(range: { start: string; end: string }, preserveDraft: boolean, hasData: boolean) {
    const needsLoad = !hasData || !rangeQueryApplied.value
      || appliedPeriodStart.value !== range.start || appliedPeriodEnd.value !== range.end
    if (!preserveDraft || needsLoad) {
      periodStart.value = range.start
      periodEnd.value = range.end
    }
    return needsLoad
  }

  return {
    run, cancelReportRequest, pendingRange, loading, error, requestedPeriod, restoreRange,
    periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd, dateQueryDirty, rangeQueryApplied,
    routeChart, chartType, changeChartType, routeStateQuery, syncRouteState,
  }
}
