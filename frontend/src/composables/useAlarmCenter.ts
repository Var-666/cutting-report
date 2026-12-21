import { useIntervalFn } from '@vueuse/core'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import { getDevices } from '../state/deviceContext'
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import type { AlarmIncidentSummary } from '../types/alarms'
import type { AlarmCenterReport } from '../api/generated/types.gen'
import { readAlarmCenter, deleteAlarmReport, getAlarmReportConfiguration, saveAlarmReportConfiguration } from '../api/alarms'

function useAlarmReportSettings() {
  const configKey = ['settings', 'alarm-reports']
  const { mutate: saveConfig, isPending: saving, error: saveError, reset: resetConfig } = useMutation({
    mutationFn: (enabled: boolean) => saveAlarmReportConfiguration({ enabled }),
    onSuccess: value => { queryClient.setQueryData(configKey, value) },
  }, queryClient)
  const { data: config, isFetching: configLoading, error: configError, refetch: readConfig } = useQuery({
    queryKey: configKey, queryFn: ({ signal }) => getAlarmReportConfiguration(signal),
  }, queryClient)
  const reportEnabled = computed(() => configError.value ? null : config.value?.enabled ?? null)
  const reportConfigBusy = computed(() => configLoading.value || saving.value)
  const reportConfigError = computed(() => configError.value ? '开关读取失败，请刷新重试'
    : saveError.value ? '开关保存失败，' + saveError.value.message : '')

  function toggleReportGeneration(enabled: boolean) {
    if (!reportConfigBusy.value && reportEnabled.value !== null) saveConfig(enabled)
  }

  function refreshConfig() {
    if (reportConfigBusy.value) return
    resetConfig()
    return readConfig()
  }

  onUnmounted(() => queryClient.removeQueries({ queryKey: configKey, type: 'inactive' }))
  return { configLoading, reportEnabled, reportConfigBusy, reportConfigError, toggleReportGeneration, refreshConfig }
}

export function useAlarmCenter() {
  const { configLoading, reportEnabled, reportConfigBusy, reportConfigError, toggleReportGeneration, refreshConfig } =
    useAlarmReportSettings()
  const centerKey = ['alarm-center', getDevices().filter(line => line.enabled && line.type === 'cutting').map(line => line.id)]
  const { mutateAsync: remove, isPending: deletingReport, error: deleteFailure, reset: resetDelete } = useMutation({
    mutationFn: ({ report_id, device_id }: AlarmCenterReport) => deleteAlarmReport(report_id, device_id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: centerKey }),
  }, queryClient)
  const deleteError = computed(() => deleteFailure.value?.message)
  const activeSeverity = ref('all')
  const onlyOpen = ref(false)
  const requestedIncident = ref(1)
  const requestedReport = ref(1)
  const { data, isFetching: reading, error: failure, refetch: loadData } = useQuery({
    queryKey: [...centerKey, activeSeverity, onlyOpen, requestedIncident, requestedReport],
    queryFn: ({ signal }) => readAlarmCenter({
      status: onlyOpen.value ? 'open' : '',
      severity: activeSeverity.value === 'all' ? '' : activeSeverity.value,
    }, requestedIncident.value, requestedReport.value, signal),
    refetchInterval: () => deletingReport.value ? false : 60_000,
    refetchIntervalInBackground: true,
  }, queryClient)
  const loading = computed(() => reading.value || deletingReport.value || configLoading.value)
  const error = computed(() => failure.value?.message)
  const shown = shallowRef(data.value)
  const changingFilter = ref(false)
  const monitors = computed(() => shown.value?.monitors ?? [])
  const incidents = computed(() => changingFilter.value ? [] : shown.value?.incidents.items ?? [])
  const reportItems = computed(() => shown.value?.reports.items ?? [])
  const incidentPage = computed(() => shown.value?.incidents.page ?? 1)
  const reportPage = computed(() => shown.value?.reports.page ?? 1)
  const reportSummary = computed(() => shown.value?.reports ?? { total: 0, completed_count: 0, page_count: 1 })
  const incidentSummary = computed<Omit<AlarmIncidentSummary, 'dominant_alarm'>>(() => shown.value?.incidents ?? {
    total: 0, all_total: 0, open_count: 0, page_count: 1,
    severity_counts: { critical: 0, high: 0, warning: 0 },
  })
  const currentTime = ref(new Date())
  useIntervalFn(() => { currentTime.value = new Date() }, 30_000)
  onUnmounted(() => {
    queryClient.removeQueries({ queryKey: centerKey, type: 'inactive' })
  })
  watch([activeSeverity, onlyOpen], () => {
    changingFilter.value = true
    requestedIncident.value = 1
  }, { flush: 'sync' })
  watch(data, value => {
    if (!value) return
    changingFilter.value = false
    shown.value = value
    currentTime.value = new Date()
  }, { immediate: true })
  watch(reading, active => {
    if (!active) return
    if (!deletingReport.value) resetDelete()
    return refreshConfig()
  })

  const incidentPageCount = computed(() => incidentSummary.value.page_count)
  const reportPageCount = computed(() => reportSummary.value.page_count)
  function selectSeverity(value: string) {
    if (loading.value || activeSeverity.value === value) return
    activeSeverity.value = value
  }

  function resetFilters() {
    activeSeverity.value = 'all'
    onlyOpen.value = false
  }

  function toggleOpenFilter() {
    if (loading.value) return
    onlyOpen.value = !onlyOpen.value
  }

  function changeIncidentPage(value: number) {
    if (loading.value || value < 1 || value > incidentPageCount.value) return
    requestedIncident.value = value
  }

  function changeReportPage(value: number) {
    if (loading.value || value < 1 || value > reportPageCount.value) return
    requestedReport.value = value
  }

  async function deleteReport(item: AlarmCenterReport) {
    if (loading.value) return false
    try {
      await remove(item)
    } catch {
      // The mutation error remains visible alongside the report.
      return false
    }
    return true
  }

  return {
    reportEnabled, reportConfigBusy, reportConfigError, toggleReportGeneration,
    shown, loading, error, loadData, monitors, incidents, reportItems, currentTime,
    activeSeverity, onlyOpen, selectSeverity, resetFilters, toggleOpenFilter,
    incidentPage, reportPage, incidentSummary, reportSummary, changeIncidentPage, changeReportPage,
    deletingReport, deleteError, deleteReport,
  }
}
