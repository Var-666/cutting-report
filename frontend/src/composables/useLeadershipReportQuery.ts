import { reportAsyncError } from '../api/browserObservations'
import type { Ref } from 'vue'
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'
import type { LeadershipReport } from '../types/reports'
import { computed, nextTick, ref, shallowRef } from 'vue'
import { getLeadershipRange, getLeadershipReport } from '../api/cutting'
import { recentTwelveMonthStart, reportToday } from '../api/reportDates'
import { mergeOwnedQuery, queryChoice, queryDateRange, sameRouteQuery } from '../utils/reportRouteState'
import { toError } from '../utils/errors'
import { useReportRequest } from './useReportRequest'
import { REPORT_POLL_LIMIT, waitForReportPoll } from '../api/reportRequests'

export function useLeadershipReportQuery({ route, router, today, routeRange, pageActive, renderCharts }: {
  route: RouteLocationNormalizedLoaded
  router: Router
  today: string
  routeRange: { start: string; end: string } | null
  pageActive: Ref<boolean>
  renderCharts: (options?: { monthly?: boolean }) => void
}) {
  const defaultPeriodStart = `${today.slice(0, 7)}-01`
  const periodStart = ref(routeRange?.start || defaultPeriodStart)
  const periodEnd = ref(routeRange?.end || today)
  const appliedPeriodStart = ref(periodStart.value)
  const appliedPeriodEnd = ref(periodEnd.value)
  const monthlyPeriodStart = ref(recentTwelveMonthStart(today))
  const monthlyPeriodEnd = ref(today)
  const defaultMonthlyView = ref(true)
  const chartType = ref(queryChoice(route.query.chart, ['bar_line', 'bar', 'line', 'area'], 'bar_line'))
  const report = shallowRef<LeadershipReport | null>(null)
  const monthlyReport = shallowRef<LeadershipReport | null>(null)
  const { run, cancelReportRequest: cancel, pendingRange, loading, error } = useReportRequest()
  const includeSummary = ref(false)
  const monthlyLoading = computed(() => loading.value && includeSummary.value)
  const pollController = shallowRef<AbortController>()
  const refreshLoading = computed(() => !!pollController.value)
  let refreshPollCount = 0
  const routeQueryKeys = ['start', 'end', 'chart']
  const dateQueryDirty = computed(() => (
    periodStart.value !== appliedPeriodStart.value || periodEnd.value !== appliedPeriodEnd.value
  ))

  function routeStateQuery() {
    return mergeOwnedQuery(route.query, routeQueryKeys, {
      start: defaultMonthlyView.value ? '' : appliedPeriodStart.value,
      end: defaultMonthlyView.value ? '' : appliedPeriodEnd.value,
      chart: chartType.value === 'bar_line' ? '' : chartType.value,
    })
  }

  async function syncRouteState() {
    const query = routeStateQuery()
    if (sameRouteQuery(query, route.query)) return
    await router.push({ query })
  }

  function cancelReportRequest() {
    cancel()
    pollController.value?.abort()
    pollController.value = undefined
  }

  async function changeChartType(value: string) {
    chartType.value = value
    const query = mergeOwnedQuery(route.query, ['chart'], { chart: value === 'bar_line' ? '' : value })
    if (pageActive.value && !sameRouteQuery(query, route.query)) await router.push({ query })
  }

  function submit(range: string, monthly: boolean, read: (signal: AbortSignal) => Promise<void>, syncRoute = false) {
    pollController.value?.abort()
    pollController.value = undefined
    includeSummary.value = monthly
    return run(range, async signal => {
      await read(signal)
      await nextTick()
      if (signal.aborted || !pageActive.value) return
      renderCharts({ monthly })
      scheduleRefreshPoll(true)
      if (syncRoute) await syncRouteState()
    })
  }

  const snapshot = computed(() => report.value?.snapshot || {})

  async function loadReport(force = false, { syncRoute = true, useAppliedPeriod = false } = {}) {
    const requestedStart = useAppliedPeriod ? appliedPeriodStart.value : periodStart.value
    const requestedEnd = useAppliedPeriod ? appliedPeriodEnd.value : periodEnd.value
    if (!requestedStart || !requestedEnd) return
    if (requestedEnd < requestedStart) {
      error.value = '结束日期不能早于开始日期'
      return
    }
    function apply(value: LeadershipReport) {
      report.value = value
      appliedPeriodStart.value = requestedStart
      appliedPeriodEnd.value = requestedEnd
      defaultMonthlyView.value = false
    }
    return submit(`${requestedStart}:${requestedEnd}`, false, async signal => {
      const result = await getLeadershipRange(requestedStart, requestedEnd, {
        force, signal, onCached: cached => {
          if (report.value) return
          apply(cached)
          nextTick(() => { if (!signal.aborted) renderCharts({ monthly: false }) }).catch(reportAsyncError)
        },
      })
      if (!signal.aborted && pageActive.value) apply(result)
    }, syncRoute)
  }

  async function restoreRouteState({ preserveDraft = false } = {}) {
    if (route.name !== 'leadership-report') return false
    const range = queryDateRange(route.query)
    const nextChartType = queryChoice(route.query.chart, ['bar_line', 'bar', 'line', 'area'], 'bar_line')
    chartType.value = nextChartType
    const routeRangeKey = range ? `${range.start}:${range.end}` : ''
    if (loading.value && (preserveDraft || pendingRange.value === routeRangeKey)) return true
    if (loading.value) cancelReportRequest()

    if (range) {
      const needsLoad = !report.value || defaultMonthlyView.value || appliedPeriodStart.value !== range.start || appliedPeriodEnd.value !== range.end
      if (!preserveDraft || needsLoad) {
        periodStart.value = range.start
        periodEnd.value = range.end
      }
      if (needsLoad) {
        await loadReport(false, { syncRoute: false })
        return true
      }
      return false
    }

    if (!preserveDraft || !report.value || !defaultMonthlyView.value) {
      periodStart.value = defaultPeriodStart
      periodEnd.value = today
    }
    if (!report.value || !defaultMonthlyView.value) {
      await loadDefaultReport()
      return true
    }
    return false
  }

  async function loadDefaultReport(force = false) {
    const currentDay = reportToday()
    return submit('', true, async signal => {
      const result = await getLeadershipReport(currentDay.slice(0, 7), {
        force, signal, onCached: cached => {
          if (report.value) return
          report.value = monthlyReport.value = cached
          nextTick(() => { if (!signal.aborted && pageActive.value) renderCharts() }).catch(reportAsyncError)
        },
      })
      if (signal.aborted || !pageActive.value) return
      const updateDraft = !queryDateRange(route.query)
        && periodStart.value === appliedPeriodStart.value && periodEnd.value === appliedPeriodEnd.value
      report.value = result
      monthlyReport.value = result
      appliedPeriodStart.value = `${currentDay.slice(0, 7)}-01`
      appliedPeriodEnd.value = currentDay
      monthlyPeriodStart.value = recentTwelveMonthStart(currentDay)
      monthlyPeriodEnd.value = currentDay
      if (updateDraft) {
        periodStart.value = appliedPeriodStart.value
        periodEnd.value = appliedPeriodEnd.value
      }
      defaultMonthlyView.value = true
    })
  }

  function scheduleRefreshPoll(reset = false) {
    if (reset) refreshPollCount = 0
    if (!pageActive.value || !snapshot.value.refreshing || refreshLoading.value) return
    pollController.value = new AbortController()
    const { signal } = pollController.value
    const start = appliedPeriodStart.value
    const end = appliedPeriodEnd.value
    const monthly = defaultMonthlyView.value
    const active = () => pageActive.value && !signal.aborted
    async function poll() {
      while (snapshot.value.refreshing && refreshPollCount < REPORT_POLL_LIMIT) {
        await waitForReportPoll(signal)
        if (!active() || loading.value) return
        const result = monthly
          ? await getLeadershipReport(start.slice(0, 7), { mode: 'poll', signal })
          : await getLeadershipRange(start, end, { mode: 'poll', signal })
        if (!active()) return
        report.value = result
        if (monthly) monthlyReport.value = result
        refreshPollCount++
        await nextTick()
        if (!active()) return
        renderCharts({ monthly })
      }
    }
    poll().catch(caught => {
      const failure = toError(caught)
      if (!signal.aborted && failure.name !== 'AbortError') error.value = failure.message
    }).finally(() => { if (!signal.aborted) pollController.value = undefined })
  }

  function retryReport() {
    return queryDateRange({ start: periodStart.value, end: periodEnd.value }) && (dateQueryDirty.value || !defaultMonthlyView.value)
      ? loadReport(true) : loadDefaultReport(true)
  }

  async function refreshRangeAnalysisReport() {
    return submit(`${appliedPeriodStart.value}:${appliedPeriodEnd.value}`, true, async signal => {
      const [refreshedReport, refreshedSummary] = await Promise.all([
        getLeadershipRange(appliedPeriodStart.value, appliedPeriodEnd.value, { force: true, signal }),
        getLeadershipReport(monthlyPeriodEnd.value.slice(0, 7), { force: true, signal }),
      ])
      if (signal.aborted || !pageActive.value) return
      report.value = refreshedReport
      monthlyReport.value = refreshedSummary
    })
  }

  function refreshAnalysisReport() {
    if (!pageActive.value || loading.value) return
    return defaultMonthlyView.value ? loadDefaultReport(true) : refreshRangeAnalysisReport()
  }

  function refreshCachedReport() {
    if (!pageActive.value || loading.value || !report.value || snapshot.value.refreshing) return
    return defaultMonthlyView.value ? loadDefaultReport() : loadReport(false, { syncRoute: false, useAppliedPeriod: true })
  }

  return { periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd, monthlyPeriodStart, monthlyPeriodEnd, defaultMonthlyView, chartType, report, monthlyReport, loading, monthlyLoading, refreshLoading, error, dateQueryDirty, routeStateQuery, cancelReportRequest, changeChartType, snapshot, loadReport, restoreRouteState, loadDefaultReport, scheduleRefreshPoll, retryReport, refreshAnalysisReport, refreshCachedReport }
}
