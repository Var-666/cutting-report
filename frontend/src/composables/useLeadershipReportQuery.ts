import { reportAsyncError } from '../api/browserObservations'
import type { Ref } from 'vue'
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'
import type { LeadershipReport } from '../types/reports'
import { computed, nextTick, ref, shallowRef } from 'vue'
import { getLeadershipRange, getLeadershipReport } from '../api/cutting'
import { recentTwelveMonthStart, reportToday } from '../api/reportDates'
import { queryDateRange } from '../utils/reportRouteState'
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
  const {
    run, loading, error, reportFailure, requestedPeriod, restoreRange, cancelReportRequest: cancel,
    periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd, dateQueryDirty, rangeQueryApplied,
    chartType, changeChartType, routeStateQuery, syncRouteState,
  } = useReportRequest({
    route, router, pageActive, start: routeRange?.start || defaultPeriodStart, end: routeRange?.end || today,
    charts: ['bar_line', 'bar', 'line', 'area'],
  })
  const defaultMonthlyView = computed(() => !rangeQueryApplied.value)
  const monthlyPeriodStart = ref(recentTwelveMonthStart(today))
  const monthlyPeriodEnd = ref(today)
  const report = shallowRef<LeadershipReport | null>(null)
  const monthlyReport = shallowRef<LeadershipReport | null>(null)
  const includeSummary = ref(false)
  const monthlyLoading = computed(() => loading.value && includeSummary.value)
  const pollController = shallowRef<AbortController>()
  const refreshLoading = computed(() => !!pollController.value)
  let refreshPollCount = 0

  function cancelPoll() {
    pollController.value?.abort()
    pollController.value = undefined
  }

  function cancelReportRequest() {
    cancel()
    cancelPoll()
  }

  function submit(range: string, monthly: boolean, read: (signal: AbortSignal) => Promise<void>, syncRoute = false) {
    cancelPoll()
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
    const period = requestedPeriod(useAppliedPeriod, report)
    if (!period) return
    return submit(period.key, false, async signal => {
      const result = await getLeadershipRange(period.start, period.end, {
        force, signal, onCached: cached => {
          if (report.value) return
          period.apply(cached)
          nextTick(() => { if (!signal.aborted) renderCharts({ monthly: false }) }).catch(reportAsyncError)
        },
      })
      if (!signal.aborted && pageActive.value) period.apply(result)
    }, syncRoute)
  }

  async function restoreRouteState({ preserveDraft = false } = {}) {
    if (route.name !== 'leadership-report') return false
    const range = queryDateRange(route.query)
    const action = restoreRange(range, preserveDraft, !!report.value, cancelReportRequest)
    if (action === 'pending') return true
    if (action === 'current') return false
    if (action === 'load') {
      await loadReport(false, { syncRoute: false })
      return true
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
      const updateDraft = !queryDateRange(route.query) && !dateQueryDirty.value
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
      rangeQueryApplied.value = false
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
    poll().catch(caught => reportFailure(signal, caught))
      .finally(() => { if (!signal.aborted) pollController.value = undefined })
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
