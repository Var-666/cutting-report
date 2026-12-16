import { reportAsyncError } from '../api/browserObservations.ts'
import type { TaskEnergyReport } from '../types/energy'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { energyRangeSource, taskEnergyDaySource, getEnergyMonthlyRange, getEnergyRange, getTaskEnergyDay } from '../api/energy'
import { pollReportUpdates, reportIsRefreshing } from '../api/reportRequests'
import { reportToday } from '../api/reportDates'
import { useDeviceSwitchQuery } from './useDeviceSwitchQuery'
import { useReportRequest } from './useReportRequest'
import { useEnergyReportSummary } from './useEnergyReportSummary'
import { mergeOwnedQuery, queryChoice, queryDateRange, sameRouteQuery } from '../utils/reportRouteState'
import { toError } from '../utils/errors'

export function useEnergyReportQuery() {
  const route = useRoute()
  const router = useRouter()
  const today = reportToday()
  const anchorDate = ref(today)
  const periodStart = ref(today)
  const periodEnd = ref(today)
  const appliedPeriodStart = ref(today)
  const appliedPeriodEnd = ref(today)
  const rangeQueryApplied = ref(false)
  const taskDay = shallowRef<TaskEnergyReport | null>(null)
  const chartType = ref(queryChoice(route.query.chart, ['bar_line', 'bar', 'line'], 'bar_line'))
  const { run, pendingRange, loading, error, cancelReportRequest } = useReportRequest()
  const pageActive = ref(true)
  const isPageActive = () => pageActive.value
  const {
    monthlyReport, summaryPeriodStart, summaryPeriodEnd, summaryLoading, summaryRefreshError,
    resetSummaryScope, loadInitialSummary, applyMonthlySummary, scheduleSummaryRefresh, pauseSummary,
  } = useEnergyReportSummary(pageActive, today)
  let routeStateReady = false

  const routeQueryKeys = ['start', 'end', 'chart']
  const dateQueryDirty = computed(() => (
    periodStart.value !== appliedPeriodStart.value || periodEnd.value !== appliedPeriodEnd.value
  ))

  function routeStateQuery() {
    return mergeOwnedQuery(route.query, routeQueryKeys, {
      start: rangeQueryApplied.value ? appliedPeriodStart.value : '',
      end: rangeQueryApplied.value ? appliedPeriodEnd.value : '',
      chart: chartType.value === 'bar_line' ? '' : chartType.value,
    })
  }

  useDeviceSwitchQuery('equipment-report', () => ({
    ...routeStateQuery(), start: appliedPeriodStart.value, end: appliedPeriodEnd.value,
  }))

  async function syncRouteState() {
    const query = routeStateQuery()
    if (sameRouteQuery(query, route.query)) return
    await router.push({ query })
  }

  async function changeChartType(value: string) {
    chartType.value = value
    const query = mergeOwnedQuery(route.query, ['chart'], { chart: value === 'bar_line' ? '' : value })
    if (isPageActive() && !sameRouteQuery(query, route.query)) await router.push({ query })
  }

  function pollRange(initial: Awaited<ReturnType<typeof getEnergyRange>>, start: string, end: string, signal: AbortSignal) {
    void pollReportUpdates(initial, energyRangeSource(start, end), value => { taskDay.value = value.task_report },
      signal, value => reportIsRefreshing(value.task_report))
      .catch(caught => { if (!signal.aborted) error.value = toError(caught).message })
  }

  const analysisReady = computed(() => Boolean(
    isPageActive()
    && taskDay.value
    && monthlyReport.value?.analysis_source_version
    && taskDay.value.period_start === appliedPeriodStart.value
    && taskDay.value.period_end === appliedPeriodEnd.value
    && !loading.value
    && !summaryLoading.value
  ))

  async function loadRange(force = false, { syncRoute = true, useAppliedPeriod = false, initialSummaryDate = '' } = {}) {
    const requestedStart = useAppliedPeriod ? appliedPeriodStart.value : periodStart.value
    const requestedEnd = useAppliedPeriod ? appliedPeriodEnd.value : periodEnd.value
    if (!requestedStart || !requestedEnd) return
    if (requestedEnd < requestedStart) {
      error.value = '结束日期不能早于开始日期'
      return
    }
    function apply(value: TaskEnergyReport) {
      taskDay.value = value
      appliedPeriodStart.value = requestedStart
      appliedPeriodEnd.value = requestedEnd
      rangeQueryApplied.value = true
    }
    return run(`${requestedStart}:${requestedEnd}`, async signal => {
      const rangeRequest = getEnergyRange(requestedStart, requestedEnd, {
        force, signal, onCached: cached => { if (!taskDay.value) apply(cached.task_report) },
      })
      if (initialSummaryDate) {
        resetSummaryScope(initialSummaryDate)
        loadInitialSummary(false).catch(reportAsyncError)
      }
      const result = await rangeRequest
      if (signal.aborted) return
      apply(result.task_report)
      pollRange(result, requestedStart, requestedEnd, signal)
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
      }).catch(caught => {
        const failure = toError(caught)
        if (!signal.aborted && failure.name !== 'AbortError') error.value = failure.message
      })
      await Promise.all([taskRequest, loadInitialSummary(force)])
    })
  }

  function pause() {
    if (isPageActive()) {
      pageActive.value = false
      cancelReportRequest()
      pauseSummary()
    }
  }

  async function initializeReport({ restoreQuery = false } = {}) {
    if (!isPageActive()) return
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
    const nextChartType = queryChoice(route.query.chart, ['bar_line', 'bar', 'line'], 'bar_line')
    chartType.value = nextChartType
    const routeRangeKey = range ? `${range.start}:${range.end}` : ''
    if (loading.value && (preserveDraft || pendingRange.value === routeRangeKey)) return true
    if (loading.value) cancelReportRequest()

    if (range) {
      const needsLoad = !taskDay.value || !rangeQueryApplied.value || appliedPeriodStart.value !== range.start || appliedPeriodEnd.value !== range.end
      if (!preserveDraft || needsLoad) {
        periodStart.value = range.start
        periodEnd.value = range.end
      }
      if (!needsLoad) return false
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
    if (!isPageActive() || loading.value) return
    return rangeQueryApplied.value
      ? refreshRangeAnalysisReport()
      : loadDefaultRanges(true)
  }

  onMounted(async () => {
    routeStateReady = true
    await initializeReport({ restoreQuery: true })
  })
  onActivated(async () => {
    if (isPageActive()) return
    pageActive.value = true
    await nextTick()
    if (!isPageActive()) return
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
  })
  onDeactivated(pause)
  onBeforeUnmount(pause)
  watch(() => route.query, async (query, previous) => {
    if (routeStateReady && isPageActive() && route.name === 'equipment-report') {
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
