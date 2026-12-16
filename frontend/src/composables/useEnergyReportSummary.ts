import type { Ref } from 'vue'
import type { EnergyPeriodReport } from '../types/energy'
import { nextTick, ref, shallowRef } from 'vue'
import { energyMonthlyRangeSource, getEnergyDay, getEnergyMonthlyRange } from '../api/energy'
import { recentTwelveMonthStart } from '../api/reportDates'
import { toError } from '../utils/errors'
import { REPORT_POLL_LIMIT, reportIsRefreshing, pollReportUpdates } from '../api/reportRequests'

export function useEnergyReportSummary(pageActive: Ref<boolean>, initialDate: string) {
  const monthlyReport = shallowRef<EnergyPeriodReport | null>(null)
  const summaryPeriodStart = ref(recentTwelveMonthStart(initialDate))
  const summaryPeriodEnd = ref(initialDate)
  const summaryLoading = ref(false)
  const summaryRefreshError = ref('')
  let initialController: AbortController | undefined
  let refreshController: AbortController | undefined
  let summaryRefreshCount = 0

  async function applyMonthlySummary(summaryResult: EnergyPeriodReport, restart = false) {
    if (!pageActive.value) return
    if (restart) {
      pauseSummary()
      summaryRefreshCount = 0
      summaryRefreshError.value = ''
    }
    monthlyReport.value = summaryResult
    await nextTick()
    scheduleSummaryRefresh(summaryResult)
  }

  function scheduleSummaryRefresh(result: EnergyPeriodReport) {
    if (refreshController || !pageActive.value || summaryRefreshError.value || summaryRefreshCount >= REPORT_POLL_LIMIT) return
    const pending = (value: EnergyPeriodReport) => reportIsRefreshing(value) || Boolean(value.syncing && value.missing_day_count)
    if (!pending(result)) return
    const controller = refreshController = new AbortController()
    const descriptor = energyMonthlyRangeSource(summaryPeriodStart.value, summaryPeriodEnd.value)
    void pollReportUpdates(result, descriptor, value => {
      summaryRefreshCount++
      monthlyReport.value = value
    }, controller.signal, pending, REPORT_POLL_LIMIT - summaryRefreshCount).catch(caught => {
      if (!controller.signal.aborted) summaryRefreshError.value = toError(caught).message
    }).finally(() => { if (refreshController === controller) refreshController = undefined })
  }

  function pauseSummary() {
    refreshController?.abort()
    refreshController = undefined
    initialController?.abort()
    initialController = undefined
    summaryLoading.value = false
  }

  function resetSummaryScope(selectedDate: string) {
    pauseSummary()
    summaryRefreshError.value = ''
    summaryRefreshCount = 0
    const recentStart = recentTwelveMonthStart(selectedDate)
    if (summaryPeriodStart.value !== recentStart || summaryPeriodEnd.value !== selectedDate) monthlyReport.value = null
    summaryPeriodStart.value = recentStart
    summaryPeriodEnd.value = selectedDate
  }

  function loadInitialSummary(force: boolean) {
    initialController?.abort()
    const controller = new AbortController()
    initialController = controller
    const signal = controller.signal
    summaryRefreshError.value = ''
    const requestedStart = summaryPeriodStart.value
    const requestedEnd = summaryPeriodEnd.value
    const current = () => pageActive.value && !signal.aborted
    function failed(cause: unknown) {
      const error = toError(cause)
      if (current() && error.name !== 'AbortError') summaryRefreshError.value = error.message
    }
    summaryLoading.value = true
    const request = getEnergyMonthlyRange(requestedStart, requestedEnd, {
      force, signal, onCached: cached => { monthlyReport.value ??= cached },
    }).then(value => {
      if (current()) return applyMonthlySummary(value)
    }).catch(failed).finally(() => {
      if (current()) summaryLoading.value = false
    })

    // Daily meter synchronization must not delay the saved monthly snapshot.
    getEnergyDay(requestedEnd, { signal }).then(async () => {
      await request
      if (!current()) return
      const value = await getEnergyMonthlyRange(requestedStart, requestedEnd, { signal })
      if (!current()) return
      summaryRefreshError.value = ''
      await applyMonthlySummary(value)
    }).catch(failed)
    return request
  }

  return {
    monthlyReport, summaryPeriodStart, summaryPeriodEnd, summaryLoading, summaryRefreshError,
    resetSummaryScope, loadInitialSummary, applyMonthlySummary, scheduleSummaryRefresh, pauseSummary,
  }
}
