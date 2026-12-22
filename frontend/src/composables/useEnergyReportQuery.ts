import { reportAsyncError } from '../api/browserObservations.ts'
import type { TaskEnergyReport } from '../types/energy'
import { computed, nextTick, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { energyRangeSource, taskEnergyDaySource, getEnergyMonthlyRange, getEnergyRange, getTaskEnergyDay } from '../api/energy'
import { pollReportUpdates, reportIsRefreshing } from '../api/reportRequests'
import { reportToday } from '../api/reportDates'
import { useDeviceSwitchQuery } from './useDeviceSwitchQuery'
import { useReportLifecycle } from './useReportLifecycle'
import { useReportRequest } from './useReportRequest'
import { useEnergyReportSummary } from './useEnergyReportSummary'
import { queryDateRange } from '../utils/reportRouteState'
import { toError } from '../utils/errors'

export function useEnergyReportQuery() {
  const route = useRoute()
  const router = useRouter()
  const today = reportToday()
  const anchorDate = ref(today)
  const pageActive = ref(true)
  const taskDay = shallowRef<TaskEnergyReport | null>(null)
  const {
    run, loading, error, reportFailure, requestedPeriod, restoreRange, cancelReportRequest,
    periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd, dateQueryDirty, rangeQueryApplied,
    chartType, changeChartType, routeStateQuery, syncRouteState,
  } = useReportRequest({
    route, router, pageActive, start: today, end: today, charts: ['bar_line', 'bar', 'line', 'area'],
  })
  const {
    monthlyReport, summaryPeriodStart, summaryPeriodEnd, summaryLoading, summaryRefreshError,
    resetSummaryScope, loadInitialSummary, applyMonthlySummary, scheduleSummaryRefresh, pauseSummary,
  } = useEnergyReportSummary(pageActive, today)
  let routeStateReady = false

  useDeviceSwitchQuery('equipment-report', () => ({
    ...routeStateQuery(), start: appliedPeriodStart.value, end: appliedPeriodEnd.value,
  }))

  function pollRange(initial: Awaited<ReturnType<typeof getEnergyRange>>, start: string, end: string, signal: AbortSignal) {
    void pollReportUpdates(initial, energyRangeSource(start, end), value => { taskDay.value = value.task_report },
      signal, value => reportIsRefreshing(value.task_report))
      .catch(caught => { if (!signal.aborted) error.value = toError(caught).message })
  }

  const analysisReady = computed(() => Boolean(
    pageActive.value
    && taskDay.value
    && monthlyReport.value?.analysis_source_version
    && taskDay.value.period_start === appliedPeriodStart.value
    && taskDay.value.period_end === appliedPeriodEnd.value
    && !loading.value
    && !summaryLoading.value
  ))

  async function loadRange(force = false, { syncRoute = true, useAppliedPeriod = false, initialSummaryDate = '' } = {}) {
    const period = requestedPeriod(useAppliedPeriod, taskDay)
    if (!period) return
    return run(period.key, async signal => {
      const rangeRequest = getEnergyRange(period.start, period.end, {
        force, signal, onCached: cached => { if (!taskDay.value) period.apply(cached.task_report) },
      })
      if (initialSummaryDate) {
        resetSummaryScope(initialSummaryDate)
        loadInitialSummary(false).catch(reportAsyncError)
      }
      const result = await rangeRequest
      if (signal.aborted) return
      period.apply(result.task_report)
      pollRange(result, period.start, period.end, signal)
      await nextTick()
      signal.throwIfAborted()
      if (syncRoute) await syncRouteState()
    })
  }

  function loadDefaultRanges(force = false) {
    return run('', async signal => {
      const selectedDate = periodStart.value
      if (appliedPeriodStart.value !== selectedDate || appliedPeriodEnd.value !== selectedDate) taskDay.value = null
      appliedPeriodStart.value = appliedPeriodEnd.value = selectedDate
      resetSummaryScope(selectedDate)
      rangeQueryApplied.value = false
      const period = { period_start: selectedDate, period_end: selectedDate }
      const taskRequest = getTaskEnergyDay(selectedDate, {
        force, signal, onCached: cached => { taskDay.value ??= { ...cached, ...period } },
      }).then(result => {
        if (signal.aborted) return
        taskDay.value = { ...result, ...period }
        void pollReportUpdates(result, taskEnergyDaySource(selectedDate), value => {
          taskDay.value = { ...value, ...period }
        }, signal).catch(caught => { if (!signal.aborted) error.value = toError(caught).message })
      }).catch(caught => reportFailure(signal, caught))
      await Promise.all([taskRequest, loadInitialSummary(force)])
    })
  }

  async function initializeReport({ restoreQuery = false } = {}) {
    if (!pageActive.value) return
    const requestedRange = restoreQuery ? queryDateRange(route.query, { maxDays: 31 }) : null
    const selectedDate = reportToday()
    anchorDate.value = selectedDate
    periodStart.value = requestedRange?.start ?? selectedDate
    periodEnd.value = requestedRange?.end ?? selectedDate
    return requestedRange ? loadRange(false, { syncRoute: false, initialSummaryDate: selectedDate }) : loadDefaultRanges()
  }

  async function restoreRouteState({ preserveDraft = false } = {}) {
    if (route.name !== 'equipment-report') return false
    const range = queryDateRange(route.query, { maxDays: 31 })
    const action = restoreRange(range, preserveDraft, !!taskDay.value)
    if (action === 'pending') return true
    if (action === 'current') return false
    if (action === 'load') {
      if (!monthlyReport.value && !summaryLoading.value) {
        await initializeReport({ restoreQuery: true })
      } else {
        await loadRange(false, { syncRoute: false })
      }
      return true
    }

    if (!taskDay.value || !monthlyReport.value || rangeQueryApplied.value) {
      await initializeReport()
      return true
    }
    if (!preserveDraft) {
      periodStart.value = appliedPeriodStart.value
      periodEnd.value = appliedPeriodEnd.value
    }
    return false
  }

  function retryReport() {
    const range = queryDateRange({ start: periodStart.value, end: periodEnd.value }, { maxDays: 31 })
    const linkedRange = queryDateRange(route.query, { maxDays: 31 })
    return rangeQueryApplied.value || range && (dateQueryDirty.value || linkedRange) ? loadRange(true) : loadDefaultRanges(true)
  }

  function refreshRangeAnalysisReport() {
    const start = appliedPeriodStart.value
    const end = appliedPeriodEnd.value
    pauseSummary()
    return run(`${start}:${end}`, async signal => {
      const [range, summary] = await Promise.all([
        getEnergyRange(start, end, { force: true, signal }),
        getEnergyMonthlyRange(summaryPeriodStart.value, summaryPeriodEnd.value, { force: true, signal }),
      ])
      if (signal.aborted) return
      taskDay.value = range.task_report
      pollRange(range, start, end, signal)
      await applyMonthlySummary(summary, true)
    })
  }

  async function refreshAnalysisReport() {
    if (!pageActive.value || loading.value) return
    return rangeQueryApplied.value
      ? refreshRangeAnalysisReport()
      : loadDefaultRanges(true)
  }

  onMounted(async () => {
    routeStateReady = true
    await initializeReport({ restoreQuery: true })
  })
  useReportLifecycle(pageActive, async () => {
    await nextTick()
    if (!pageActive.value) return
    if (routeStateReady && await restoreRouteState()) return
    if (!loading.value && (!taskDay.value || !monthlyReport.value && !summaryLoading.value)) {
      await initializeReport({ restoreQuery: true })
      return
    }
    if (monthlyReport.value?.syncing) scheduleSummaryRefresh(monthlyReport.value)
    else if (routeStateReady && taskDay.value && monthlyReport.value && !loading.value) {
      if (rangeQueryApplied.value) loadRange(false, { syncRoute: false, useAppliedPeriod: true }).catch(reportAsyncError)
      else initializeReport().catch(reportAsyncError)
    }
  }, () => {
    cancelReportRequest()
    pauseSummary()
  })
  watch(() => route.query, async (query, previous) => {
    if (routeStateReady && pageActive.value && route.name === 'equipment-report') {
      await restoreRouteState({ preserveDraft: query.start === previous.start && query.end === previous.end })
    }
  }, { deep: true })

  return {
    anchorDate, periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd,
    summaryPeriodStart, summaryPeriodEnd, taskDay, monthlyReport, chartType, loading, summaryLoading, summaryRefreshError,
    error, pageActive, rangeQueryApplied, dateQueryDirty, analysisReady,
    loadRange, loadDefaultRanges, changeChartType, initializeReport, retryReport, refreshAnalysisReport,
  }
}
