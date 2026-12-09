import { computed, nextTick, reactive, readonly, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { reportAsyncError } from '../api/browserObservations'
import { generateWorkshopDailyReport, getLatestWorkshopProductionDate, listWorkshopRangeTasks, listWorkshopTasks } from '../api/cutting'
import { getDeviceId } from '../api/deviceContext'
import { reportToday } from '../api/reportDates'
import { pollReportUpdates } from '../api/reportRequests'
import type { WorkshopResult, WorkshopTask } from '../types/reports'
import { toError } from '../utils/errors'
import { mergeOwnedQuery, queryChoice, queryDateRange, queryPositiveInteger, queryText, sameRouteQuery } from '../utils/reportRouteState'
import { useDeviceSwitchQuery } from './useDeviceSwitchQuery'

interface WorkshopReportDataOptions {
  mode: () => string
  beforeApply: () => void
  onRows: (rows: WorkshopTask[]) => void
  onWorkerRefreshed: () => void
}

export function useWorkshopReportData(options: WorkshopReportDataOptions) {
  const route = useRoute()
  const router = useRouter()
  const today = reportToday()
  const pageSize = 10
  const filters = reactive({ reportDate: today, startDate: today, endDate: today, projectName: '', taskId: '', confirmationStatus: 'all' })
  const appliedRouteState = reactive({ startDate: today, endDate: today, projectName: '', taskId: '', confirmationStatus: 'all', page: 1, defaultView: true })
  const result = ref<WorkshopResult>({ analysis_source_version: '', report: null, items: [], total: 0, page: 1, page_size: pageSize, project_names: [], confirmed_count: 0, worker_summaries: [], duration_distribution: [], status_distribution: [], top_cut_length_tasks: [] })
  const loading = ref(false)
  const error = ref('')
  const pageActive = ref(true)
  const defaultReportView = ref(true)
  const chartType = ref(options.mode() === 'manager' ? queryChoice(route.query.chart, ['bar_line', 'bar', 'line', 'area'], 'bar_line') : 'bar_line')
  const isWorker = computed(() => options.mode() === 'worker')
  const dateQueryDirty = computed(() => !isWorker.value && (
    filters.startDate !== appliedRouteState.startDate || filters.endDate !== appliedRouteState.endDate
  ))

  let statisticsPollController: AbortController | null = null
  let requestController: AbortController | null = null
  let requestSequence = 0
  let routeStateReady = false
  const restoringRouteState = ref(false)
  let requestPending = false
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

  function beginRequest() {
    requestController?.abort()
    statisticsPollController?.abort()
    statisticsPollController = null
    requestController = new AbortController()
    requestPending = true
    return { sequence: ++requestSequence, signal: requestController.signal }
  }

  function clearReport() {
    result.value = { analysis_source_version: '', report: null, items: [], total: 0, page: 1, page_size: pageSize, project_names: [], confirmed_count: 0, worker_summaries: [], duration_distribution: [], status_distribution: [], top_cut_length_tasks: [] }
  }

  function appliedTaskFilters() {
    const { startDate, endDate, taskId, projectName, confirmationStatus } = appliedRouteState
    return { ...filters, startDate, endDate, taskId, projectName, confirmationStatus }
  }

  async function load(page = 1, { silent = false, ensureReport = true, force = false, syncRoute = false, useAppliedFilters = false,
    scope = undefined as typeof filters | undefined, defaultView = undefined as boolean | undefined } = {}) {
    const appliedDefaultView = defaultView ?? (useAppliedFilters ? appliedRouteState.defaultView : defaultReportView.value)
    const submitted = scope ?? (!isWorker.value && useAppliedFilters ? appliedTaskFilters() : { ...filters })
    if (!isWorker.value && !queryDateRange({ start: submitted.startDate, end: submitted.endDate })) {
      retryFailedLoad = null
      error.value = '结束日期不能早于开始日期'
      return
    }
    const { sequence, signal } = beginRequest()
    const isCurrent = () => pageActive.value && !signal.aborted && sequence === requestSequence
      && (!isWorker.value || submitted.reportDate === filters.reportDate)
    if (!silent) {
      loading.value = true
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
      let data = isWorker.value
        ? await listWorkshopTasks(query, { force, signal })
        : await listWorkshopRangeTasks(query, { force, signal })
      if (isWorker.value && ensureReport) {
        if (!isCurrent()) return
        if (data.report) savedWorkerResult = data
        await generateWorkshopDailyReport(query.reportDate, { signal })
        if (!isCurrent()) return
        data = await listWorkshopTasks(query, { force: true, signal })
      }
      if (isCurrent()) {
        requestPending = false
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
        if (!isWorker.value && data.meta?.report_data.refreshing) {
          const pollController = new AbortController()
          statisticsPollController = pollController
          void pollReportUpdates(data, () => listWorkshopRangeTasks(query, { mode: 'poll', signal: pollController.signal }), updated => {
            if (pageActive.value && !pollController.signal.aborted && sequence === requestSequence) {
              result.value = updated
              options.onRows(updated.items)
            }
          }, pollController.signal).catch(caught => {
            if (pageActive.value && !pollController.signal.aborted && sequence === requestSequence) {
              retryFailedLoad = () => load(data.page, { force: true, useAppliedFilters: true })
              error.value = toError(caught).message
            }
          }).finally(() => { if (statisticsPollController === pollController) statisticsPollController = null })
        }
        if (syncRoute) await syncRouteState()
      }
    } catch (caught) {
      const exception = toError(caught)
      if (exception.name !== 'AbortError' && isCurrent() && !silent) {
        if (savedWorkerResult) {
          result.value = savedWorkerResult
          options.onRows(savedWorkerResult.items)
        }
        retryFailedLoad = () => load(page, { ensureReport, force: true, syncRoute, scope: submitted, defaultView: appliedDefaultView })
        error.value = savedWorkerResult ? `已显示保存的日报。刷新失败：${exception.message}` : exception.message
      }
    } finally {
      if (sequence === requestSequence) {
        requestPending = false
        if (!silent) loading.value = false
        requestController = null
        if (isWorker.value && pageActive.value && !signal.aborted) options.onWorkerRefreshed()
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

  function requestedRouteState() {
    const range = queryDateRange(route.query)
    return {
      range,
      chartType: queryChoice(route.query.chart, ['bar_line', 'bar', 'line', 'area'], 'bar_line'),
      taskId: range && queryText(route.query.task_line) === getDeviceId() ? queryText(route.query.task).trim() : '',
      projectName: range ? queryText(route.query.project).trim() : '',
      confirmationStatus: range ? queryChoice(route.query.confirmation, ['all', 'unconfirmed', 'confirmed'], 'all') : 'all',
      page: range ? queryPositiveInteger(route.query.page) : 1,
    }
  }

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

  async function initializeReport({ restoreQuery = false } = {}) {
    const requested = restoreQuery ? requestedRouteState() : null
    const { sequence, signal } = beginRequest()
    loading.value = true
    error.value = ''
    try {
      const selectedDate = reportToday()
      const reportDate = isWorker.value
        ? (await getLatestWorkshopProductionDate(selectedDate, { signal })).report_date
        : selectedDate
      if (!pageActive.value || signal.aborted || sequence !== requestSequence) return
      if (reportDate) {
        if (!isWorker.value && (filters.startDate !== reportDate || filters.endDate !== reportDate)) clearReport()
        filters.reportDate = reportDate
        filters.startDate = reportDate
        filters.endDate = reportDate
      }
      if (!isWorker.value) {
        filters.taskId = ''
        filters.projectName = ''
        filters.confirmationStatus = 'all'
      }
      defaultReportView.value = true
    } catch (caught) {
      const exception = toError(caught)
      if (exception.name !== 'AbortError' && sequence === requestSequence) error.value = exception.message
    }
    if (!pageActive.value || signal.aborted || sequence !== requestSequence) return
    if (requested?.range) {
      await applyRequestedRouteState(requested)
      defaultReportView.value = false
    }
    await load(requested?.page || 1, { force: false })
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
    requestSequence += 1
    requestController?.abort()
    requestController = null
    requestPending = false
    loading.value = false
  }

  function resetWorkerReport() {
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
      if (defaultReportView.value && !dateQueryDirty.value
          && filters.projectName === appliedRouteState.projectName
          && filters.confirmationStatus === appliedRouteState.confirmationStatus) initializeReport().catch(reportAsyncError)
      else load(result.value.page, { ensureReport: false, useAppliedFilters: true }).catch(reportAsyncError)
    }
  }

  function pauseReport() {
    statisticsPollController?.abort()
    statisticsPollController = null
    if (!pageActive.value) return false
    pageActive.value = false
    cancelPendingRead()
    return true
  }

  watch(() => route.query, async (query, previous) => {
    if (!routeStateReady || !pageActive.value || isWorker.value || route.name !== 'workshop-report') return
    if (routeQueryKeys.every(key => key === 'chart' || queryText(query[key]) === queryText(previous[key]))) {
      chartType.value = requestedRouteState().chartType
      return
    }
    if (requestPending) cancelPendingRead()
    await restoreRouteState()
  }, { deep: true })

  return {
    isWorker, filters, appliedRouteState, result, loading, error, pageActive, chartType, dateQueryDirty,
    restoringRouteState: readonly(restoringRouteState),
    load, refreshAnalysisReport, applyTaskFilters, clearTaskLocation, retryReport, changePage, changeChartType,
    resetWorkerReport, mountReport, resumeReport, pauseReport,
  }
}
