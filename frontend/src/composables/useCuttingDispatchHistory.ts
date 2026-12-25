import type { Ref } from 'vue'
import type { CuttingDispatch } from '../types/cutting'
import type { DispatchTrend } from '../api/generated/types.gen'
import type { DispatchHistoryFilters, DispatchTrendFilters } from '../api/dispatch'
import { offsetReportDate, reportToday } from '../api/reportDates'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { reportAsyncError } from '../api/browserObservations'
import { queryClient } from '../api/queryClient'
import { getDeviceId } from '../state/deviceContext'
import { listCuttingDispatches, getCuttingDispatchTrend } from '../api/dispatch'

export function useCuttingDispatchHistory({ pageActive, isBusy }: { pageActive: Ref<boolean>; isBusy: () => boolean }) {
  const isPageActive = () => pageActive.value
  const polling = ref(false)
  // Each query holds only the currently displayed live selection. Never use
  // another filter's cached rows while the new request is in flight.
  const prefix = ['dispatch-history', getDeviceId()]
  const histories = ref<CuttingDispatch[]>([])
  const historyPage = ref(1)
  const historyPageSize = 10
  const historyTotal = ref(0)
  const historyFilters = ref<DispatchHistoryFilters>({})
  const trend = ref<DispatchTrend | null>(null)
  function defaultPeriod(): DispatchTrendFilters {
    const end = reportToday()
    return { start_date: offsetReportDate(end, -6), end_date: end }
  }
  const trendFilters = ref<DispatchTrendFilters>(defaultPeriod())
  const selectedHistoryDay = computed(() => historyFilters.value.start_date === historyFilters.value.end_date ? historyFilters.value.start_date || '' : '')
  const historyDateType = computed(() => historyFilters.value.date_type || 'sent')
  const historySelectionLabel = computed(() => {
    const filters = historyFilters.value
    if (!filters.start_date) return '全部派发记录（包含待处理和失败记录）'
    return `${filters.start_date}${filters.start_date === filters.end_date ? '' : ` 至 ${filters.end_date}`} ${historyDateType.value === 'completed' ? '加工完成记录' : '成功派发记录'}`
  })
  const historyPageCount = computed(() => Math.max(1, Math.ceil(historyTotal.value / historyPageSize)))

  const target = ref<number>()
  // 轮询仍刷新已显示页，不能覆盖用户翻页失败后的重试目标。
  const failedTurn = ref<{ page: number; message: string }>()
  const trendQuery = useQuery({
    queryKey: [...prefix, 'trend'], enabled: false, gcTime: Infinity,
    queryFn: ({ signal }) => getCuttingDispatchTrend({ ...trendFilters.value }, { signal }),
  }, queryClient)
  const manualTrend = ref(false)
  const history = useQuery({
    queryKey: [...prefix, 'rows'],
    enabled: polling, gcTime: Infinity, staleTime: Infinity, initialData: null, refetchOnMount: false,
    refetchInterval: 5000,
    queryFn: async ({ signal }) => {
      // One background tick refreshes both panels, each with independent errors.
      if (target.value == null) {
        if (document.hidden || isBusy() || !isPageActive()) return null
        if (!trendQuery.isFetching.value) trendQuery.refetch().catch(reportAsyncError)
      }
      const filters = { ...historyFilters.value, pageSize: historyPageSize }
      const page = target.value ?? historyPage.value
      const data = await listCuttingDispatches({ ...filters, page }, { signal })
      const last = Math.max(1, Math.ceil(data.total / historyPageSize))
      return page > last ? listCuttingDispatches({ ...filters, page: last }, { signal }) : data
    },
  }, queryClient)
  const historyLoading = computed(() => target.value != null && history.isFetching.value)
  const trendLoading = computed(() => manualTrend.value && trendQuery.isFetching.value)
  const historyError = computed(() => failedTurn.value?.message ?? history.error.value?.message ?? '')
  const trendError = computed(() => trendQuery.error.value?.message ?? '')
  watch(history.data, data => {
    if (!data || !isPageActive()) return
    histories.value = data.items
    historyTotal.value = data.total
    historyPage.value = data.page
  })
  watch(trendQuery.data, data => { if (data && isPageActive()) trend.value = data })

  async function read(kind: string, refetch: () => Promise<unknown>, signal?: AbortSignal) {
    const cancel = () => { queryClient.cancelQueries({ queryKey: [...prefix, kind] }).catch(reportAsyncError) }
    if (queryClient.isFetching({ queryKey: [...prefix, kind] })) cancel()
    signal?.addEventListener('abort', cancel, { once: true })
    try { await refetch() } finally { signal?.removeEventListener('abort', cancel) }
  }
  async function loadHistory({ signal, page = failedTurn.value?.page ?? historyPage.value }: { signal?: AbortSignal; page?: number } = {}) {
    if (!isPageActive() || signal?.aborted) return
    target.value = page
    await read('rows', history.refetch, signal)
    if (history.isFetching.value || target.value !== page) return
    target.value = undefined
    if (signal?.aborted || !isPageActive()) return
    failedTurn.value = history.error.value && page !== historyPage.value
      ? { page, message: `第 ${page} 页读取失败，${history.error.value.message}` }
      : undefined
  }

  async function changeHistoryPage(value: number) {
    if (historyLoading.value || isBusy() || value < 1 || value > historyPageCount.value) return
    await loadHistory({ page: value })
  }

  async function loadTrend({ signal }: { signal?: AbortSignal } = {}) {
    if (!isPageActive() || signal?.aborted) return
    manualTrend.value = true
    await read('trend', trendQuery.refetch, signal)
    if (!trendQuery.isFetching.value) manualTrend.value = false
  }

  async function refreshHistory(options: { signal?: AbortSignal } = {}) {
    await Promise.all([loadHistory({ ...options, page: historyPage.value }), loadTrend(options)])
  }

  function resetRows(filters: DispatchHistoryFilters) {
    failedTurn.value = undefined
    historyFilters.value = { ...filters }
    historyPage.value = 1
    histories.value = []
    historyTotal.value = 0
  }

  async function applyHistoryFilters(filters: DispatchTrendFilters) {
    if (!isPageActive() || isBusy()) return
    trendFilters.value = { ...filters }
    trend.value = null
    resetRows(filters)
    await refreshHistory()
  }

  async function selectHistoryDay(day: string, dateType: 'sent' | 'completed' = 'sent') {
    if (!isPageActive() || isBusy() || trendLoading.value || !trend.value?.items.some(item => item.date === day)) return
    resetRows({ ...trendFilters.value, start_date: day, end_date: day, date_type: dateType })
    await loadHistory()
  }

  async function clearHistoryFilters() {
    if (!isPageActive() || isBusy()) return
    trendFilters.value = defaultPeriod()
    trend.value = null
    resetRows({})
    await refreshHistory()
  }

  // The two live panels have no reusable data outside this dispatch view.
  onScopeDispose(() => queryClient.removeQueries({ queryKey: prefix, type: 'inactive' }))
  function startHistoryPolling() { polling.value = isPageActive() }
  function pauseHistory() {
    polling.value = false
    queryClient.cancelQueries({ queryKey: prefix }).catch(reportAsyncError)
  }

  return { histories, historyPage, historyPageSize, historyTotal, historyLoading, historyError,
    trend, trendLoading, trendError, trendFilters, selectedHistoryDay, historyDateType, historySelectionLabel,
    loadHistory, loadTrend, refreshHistory, applyHistoryFilters, selectHistoryDay, clearHistoryFilters,
    changeHistoryPage, startHistoryPolling, pauseHistory }
}
