import { computed, nextTick, reactive, readonly, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { reportAsyncError } from '../api/browserObservations'
import { generateWorkshopDailyReport, getLatestWorkshopProductionDate, workshopTaskSource, workshopRangeSource } from '../api/cutting'
import { getDeviceId } from '../state/deviceContext'
import { reportToday } from '../api/reportDates'
import { useReportSeries } from './useReportSeries'
import type { LatestProductionDate } from '../api/generated/types.gen'
import type { WorkshopResult, WorkshopTask } from '../types/reports'
import { toError } from '../utils/errors'
import { mergeOwnedQuery, queryChoice, queryDateRange, queryText, sameRouteQuery, workshopReportQuery } from '../utils/reportRouteState'
import { useDeviceSwitchQuery } from './useDeviceSwitchQuery'

interface WorkshopReportDataOptions {
  mode: () => string
  beforeApply: () => void
  onRows: (rows: WorkshopTask[]) => void
  workerBusy: () => boolean
  onWorkerRefreshed: () => void
}

export function useWorkshopReportData(options: WorkshopReportDataOptions) {
  const route = useRoute()
  const router = useRouter()
  const today = reportToday()
  const pageSize = 10
  const filters = reactive({ reportDate: today, startDate: today, endDate: today, projectName: '', taskId: '', confirmationStatus: 'all' })
  const appliedRouteState = reactive({ startDate: today, endDate: today, projectName: '', taskId: '', confirmationStatus: 'all', page: 1, defaultView: true })
  const emptyResult = (): WorkshopResult => ({ analysis_source_version: '', report: null, items: [], total: 0, page: 1, page_size: pageSize, project_names: [], confirmed_count: 0, worker_summaries: [], duration_distribution: [], status_distribution: [], top_cut_length_tasks: [] })
  const result = shallowRef(emptyResult())
  const latestDate = shallowRef<LatestProductionDate>()
  const phase = ref<'reading' | 'background' | 'syncing'>()
  const loading = computed(() => phase.value === 'reading' || phase.value === 'syncing')
  const requestPending = computed(() => phase.value === 'reading' || phase.value === 'background')
  const error = ref('')
  const pageActive = ref(true)
  const defaultReportView = ref(true)
  const chartType = ref(options.mode() === 'manager' ? queryChoice(route.query.chart, ['bar_line', 'bar', 'line', 'area'], 'bar_line') : 'bar_line')
  const isWorker = computed(() => options.mode() === 'worker')
  const dateQueryDirty = computed(() => !isWorker.value && (
    filters.startDate !== appliedRouteState.startDate || filters.endDate !== appliedRouteState.endDate
  ))

  let requestController: AbortController | null = null
  let routeStateReady = false
  const restoringRouteState = ref(false)
  let retryFailedLoad: (() => Promise<void>) | null = null

  const routeQueryKeys = ['start', 'end', 'project', 'confirmation', 'page', 'chart', 'task', 'task_line']

  function routeStateQuery() {
    return mergeOwnedQuery(route.query, routeQueryKeys, {
      start: appliedRouteState.defaultView ? '' : appliedRouteState.startDate,
      end: appliedRouteState.defaultView ? '' : appliedRouteState.endDate,
      project: appliedRouteState.projectName,
      task: appliedRouteState.taskId,
      task_line: appliedRouteState.taskId ? getDeviceId() : '',
      confirmation: appliedRouteState.confirmationStatus === 'all' ? '' : appliedRouteState.confirmationStatus,
      page: appliedRouteState.page === 1 ? '' : appliedRouteState.page,
      chart: chartType.value === 'bar_line' ? '' : chartType.value,
    })
  }

  useDeviceSwitchQuery(isWorker.value ? 'worker-tasks' : 'workshop-report', () => ({
    ...routeStateQuery(),
    task: undefined,
    task_line: undefined,
    page: undefined,
    start: isWorker.value ? filters.reportDate : appliedRouteState.startDate,
    end: isWorker.value ? filters.reportDate : appliedRouteState.endDate,
  }))

  async function syncRouteState() {
    if (isWorker.value || route.name !== 'workshop-report') return
    const query = routeStateQuery()
    if (sameRouteQuery(query, route.query)) return
    await router.push({ query })
  }

  async function changeChartType(value: string) {
    chartType.value = value
    const query = mergeOwnedQuery(route.query, ['chart'], { chart: value === 'bar_line' ? '' : value })
    if (routeStateReady && pageActive.value && !sameRouteQuery(query, route.query)) await router.push({ query })
  }

  function beginRequest(silent = false) {
    requestController?.abort()
    requestController = new AbortController()
    phase.value = silent ? 'background' : 'reading'
    return requestController.signal
  }

  function clearReport() {
    result.value = emptyResult()
  }

  function appliedTaskFilters() {
    const { startDate, endDate, taskId, projectName, confirmationStatus } = appliedRouteState
    return { ...filters, startDate, endDate, taskId, projectName, confirmationStatus }
  }

  const range = shallowRef<ReturnType<typeof workshopRangeSource>>()
  const tasks = useReportSeries<WorkshopResult>(
    () => range.value ?? { key: ['workshop', 'inactive'], source: '', lineId: '' },
    () => 0, () => !!range.value && pageActive.value,
    isWorker.value ? computed(() => result.value.report && !loading.value && !options.workerBusy() ? 5000 : false) : undefined,
  )
  watch([tasks.data, tasks.error], ([data, message]) => {
    if (!range.value || !pageActive.value || requestPending.value || tasks.loading.value) return
    if (message) {
      if (isWorker.value) return
      error.value = message
      retryFailedLoad = () => load(result.value.page, { force: true, useAppliedFilters: true })
    } else if (data && data !== result.value) {
      result.value = data
      options.onRows(data.items)
      if (isWorker.value) options.onWorkerRefreshed()
    }
  })

  async function load(page = 1, { silent = false, ensureReport = true, force = false, syncRoute = false, useAppliedFilters = false,
    scope = undefined as typeof filters | undefined, defaultView = undefined as boolean | undefined } = {}) {
    const appliedDefaultView = defaultView ?? (useAppliedFilters ? appliedRouteState.defaultView : defaultReportView.value)
    const submitted = scope ?? (!isWorker.value && useAppliedFilters ? appliedTaskFilters() : { ...filters })
    if (!isWorker.value && !queryDateRange({ start: submitted.startDate, end: submitted.endDate })) {
      retryFailedLoad = null
      error.value = '结束日期不能早于开始日期'
      return
    }
    const signal = beginRequest(silent)
    const isCurrent = () => pageActive.value && !signal.aborted
      && (!isWorker.value || submitted.reportDate === filters.reportDate)
    if (!silent) {
      error.value = ''
      retryFailedLoad = null
    }
    let savedWorkerResult: WorkshopResult | undefined
    try {
      const query = {
        ...submitted,
        sortMode: options.mode(),
        page,
        pageSize: result.value.page_size,
      }
      const applyRows = (data: WorkshopResult) => {
        result.value = data
        if (!isWorker.value) {
          filters.taskId = query.taskId
          Object.assign(appliedRouteState, {
            startDate: query.startDate,
            endDate: query.endDate,
            taskId: query.taskId,
            projectName: query.projectName,
            confirmationStatus: query.confirmationStatus,
            page: data.page,
            defaultView: appliedDefaultView,
          })
        }
        options.onRows(data.items)
      }
      const next = isWorker.value ? workshopTaskSource(query) : workshopRangeSource(query)
      const same = next.source === range.value?.source && next.lineId === range.value.lineId
      if (!same) range.value = next
      await nextTick()
      if (!isCurrent()) return
      if (!isWorker.value && tasks.loading.value && tasks.data.value && !result.value.meta && !result.value.items.length) applyRows(tasks.data.value)
      if (force && same && !isWorker.value) await tasks.retry()
      else if (force || tasks.loading.value || tasks.isStale.value) await tasks.refetch({ cancelRefetch: false })
      if (!isCurrent()) return
      if (tasks.error.value) throw new Error(tasks.error.value)
      let data = tasks.data.value
      if (!data) return
      if (isWorker.value && ensureReport) {
        if (data.report) savedWorkerResult = data
        await generateWorkshopDailyReport(query.reportDate, { signal })
        if (!isCurrent()) return
        const refreshed = await tasks.refetch({ throwOnError: true })
        if (!refreshed.data) return
        data = refreshed.data.value
      }
      if (isCurrent()) {
        phase.value = silent ? undefined : 'syncing'
        if (!silent || data !== result.value) applyRows(data)
        if (syncRoute) await syncRouteState()
      }
    } catch (caught) {
      const exception = toError(caught)
      if (exception.name !== 'AbortError' && isCurrent() && (!silent || !isWorker.value)) {
        if (savedWorkerResult) {
          result.value = savedWorkerResult
          options.onRows(savedWorkerResult.items)
        }
        retryFailedLoad = () => load(page, { ensureReport, force: true, syncRoute, scope: submitted, defaultView: appliedDefaultView })
        error.value = savedWorkerResult ? `已显示保存的日报。刷新失败：${exception.message}` : exception.message
      }
    } finally {
      if (!signal.aborted) {
        phase.value = undefined
        if (isWorker.value && pageActive.value) options.onWorkerRefreshed()
      }
    }
  }

  function refreshAnalysisReport() {
    if (!pageActive.value || isWorker.value || loading.value) return
    return load(result.value.page, { ensureReport: false, force: true, useAppliedFilters: true })
  }

  function applyTaskFilters() {
    if (!isWorker.value && result.value.report && !dateQueryDirty.value
        && filters.projectName === appliedRouteState.projectName
        && filters.taskId === appliedRouteState.taskId
        && filters.confirmationStatus === appliedRouteState.confirmationStatus) {
      return refreshAnalysisReport()
    }
    filters.taskId = ''
    defaultReportView.value = false
    options.beforeApply()
    load(1, { force: isWorker.value, syncRoute: !isWorker.value }).catch(reportAsyncError)
  }

  function clearTaskLocation() {
    if (loading.value) return
    return load(1, { scope: { ...appliedTaskFilters(), taskId: '' }, syncRoute: true })
  }

  function retryReport() {
    if (!loading.value) return retryFailedLoad ? retryFailedLoad() : applyTaskFilters()
  }

  function changePage(page: number) {
    return load(page, { syncRoute: !isWorker.value, useAppliedFilters: !isWorker.value })
  }

  const requestedRouteState = () => workshopReportQuery(route.query, getDeviceId())

  async function applyRequestedRouteState(state: ReturnType<typeof requestedRouteState>) {
    restoringRouteState.value = true
    chartType.value = state.chartType
    if (state.range) {
      if (isWorker.value) filters.reportDate = state.range.start
      filters.startDate = state.range.start
      filters.endDate = state.range.end
      filters.taskId = state.taskId
      filters.projectName = state.projectName
      filters.confirmationStatus = state.confirmationStatus
    }
    await nextTick()
    restoringRouteState.value = false
  }

  async function initializeReport({ restoreQuery = false, refreshDate = false } = {}) {
    const requested = restoreQuery ? requestedRouteState() : null
    const signal = beginRequest()
    const current = () => !signal.aborted && pageActive.value
    error.value = ''
    try {
      const selectedDate = reportToday()
      const initialDate = filters.reportDate
      const latest = isWorker.value && !requested?.range
        ? await getLatestWorkshopProductionDate(selectedDate, { signal, force: refreshDate })
        : undefined
      if (!current()) return
      if (isWorker.value && initialDate !== filters.reportDate) {
        phase.value = undefined
        return
      }
      const reportDate = latest?.report_date ?? selectedDate
      if (!isWorker.value && (filters.startDate !== reportDate || filters.endDate !== reportDate)) clearReport()
      filters.reportDate = reportDate
      filters.startDate = reportDate
      filters.endDate = reportDate
      if (!isWorker.value) {
        filters.taskId = ''
        filters.projectName = ''
        filters.confirmationStatus = 'all'
      }
      defaultReportView.value = true
      latestDate.value = latest
    } catch (caught) {
      if (!current()) return
      phase.value = undefined
      const exception = toError(caught)
      if (exception.name !== 'AbortError') {
        error.value = exception.message
        retryFailedLoad = () => initializeReport({ restoreQuery, refreshDate: true })
      }
      return
    }
    if (!current()) return
    if (requested?.range) {
      await applyRequestedRouteState(requested)
      defaultReportView.value = false
    }
    if (isWorker.value) await nextTick()
    if (current()) await load(requested?.page || 1, { force: false })
  }

  async function restoreRouteState() {
    if (isWorker.value || route.name !== 'workshop-report') return false
    if (result.value.report && sameRouteQuery(route.query, routeStateQuery())) return false
    const requested = requestedRouteState()
    await applyRequestedRouteState(requested)

    if (!requested.range) {
      if (!result.value.report || !defaultReportView.value) {
        await initializeReport()
        return true
      }
      return false
    }

    defaultReportView.value = false
    if (
      !result.value.report
      || appliedRouteState.startDate !== requested.range.start
      || appliedRouteState.endDate !== requested.range.end
      || appliedRouteState.taskId !== requested.taskId
      || appliedRouteState.projectName !== requested.projectName
      || appliedRouteState.confirmationStatus !== requested.confirmationStatus
      || appliedRouteState.page !== requested.page
    ) {
      await load(requested.page, { force: false })
      return true
    }
    return false
  }

  function cancelPendingRead() {
    range.value = undefined
    requestController?.abort()
    requestController = null
    phase.value = undefined
  }

  function resetWorkerReport() {
    range.value = undefined
    clearReport()
    error.value = ''
    retryFailedLoad = null
  }

  async function mountReport() {
    await initializeReport({ restoreQuery: true })
    routeStateReady = true
  }

  async function resumeReport(mayRefreshWorker: boolean) {
    if (routeStateReady && await restoreRouteState()) return
    if (!result.value.report && !loading.value) {
      await initializeReport({ restoreQuery: true })
      return
    }
    if (isWorker.value && result.value.report && !loading.value && mayRefreshWorker) {
      load(result.value.page, { silent: true, ensureReport: false, force: true }).catch(reportAsyncError)
    } else if (!isWorker.value && routeStateReady && result.value.report && !loading.value) {
      if (defaultReportView.value && appliedRouteState.startDate !== reportToday() && !dateQueryDirty.value
          && filters.projectName === appliedRouteState.projectName
          && filters.confirmationStatus === appliedRouteState.confirmationStatus) initializeReport().catch(reportAsyncError)
      else load(result.value.page, { silent: !error.value, ensureReport: false, useAppliedFilters: true }).catch(reportAsyncError)
    }
  }

  watch(() => route.query, async (query, previous) => {
    if (!routeStateReady || !pageActive.value || isWorker.value || route.name !== 'workshop-report') return
    if (routeQueryKeys.every(key => key === 'chart' || queryText(query[key]) === queryText(previous[key]))) {
      chartType.value = requestedRouteState().chartType
      return
    }
    if (requestPending.value) cancelPendingRead()
    await restoreRouteState()
  }, { deep: true })

  return {
    isWorker, filters, appliedRouteState, result, latestDate, loading, error, pageActive, chartType, dateQueryDirty,
    restoringRouteState: readonly(restoringRouteState),
    load, refreshAnalysisReport, applyTaskFilters, clearTaskLocation, retryReport, changePage, changeChartType,
    resetWorkerReport, mountReport, resumeReport, pauseReport: cancelPendingRead,
  }
}
