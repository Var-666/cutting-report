<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'
import { REPORT_ANALYSIS_RESULT_CHECK_INTERVAL, REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL } from '../api/reportRequests'

import type { AnalysisRequest, AnalysisResult, LeadershipReport } from '../types/reports'
import type { PropType } from 'vue'

import { toError } from '../utils/errors'

import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { analyzeReport, getAnalysisVersion, getLatestAnalysis } from '../api/cutting.ts'
import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import ReportAnalysis from './ReportAnalysis.vue'
import { getDeviceId, subscribeDevices } from '../api/deviceContext.ts'

const props = defineProps({
  reportType: { type: String as PropType<AnalysisRequest['reportType']>, required: true },
  reportDate: { type: String, default: '' },
  periodStart: { type: String, default: '' },
  periodEnd: { type: String, default: '' },
  summaryPeriodStart: { type: String, default: '' },
  summaryPeriodEnd: { type: String, default: '' },
  ready: { type: Boolean, default: false },
  dataVersion: { type: String, default: '' },
  summaryDataVersion: { type: String, default: '' },
  workshopScope: { type: Object as PropType<AnalysisRequest['workshopScope']>, default: undefined },
  versionCheckEnabled: { type: Boolean, default: false },
  prefetchLatest: { type: Boolean, default: false },
  leadershipReport: { type: Object as PropType<LeadershipReport | null>, default: null },
})
const emit = defineEmits<{ 'refresh-report': [] }>()

const analysis = ref<AnalysisResult | null>(null)
const activeRequestKey = ref('')
const loading = computed(() => Boolean(activeRequestKey.value))
const readingLatest = ref(false)
const error = ref('')
let displayedRequestKey = ''
let displayedScope = ''
let checkedCacheScope = ''
const deviceId = ref(getDeviceId())
const unsubscribeDevice = subscribeDevices(() => { deviceId.value = getDeviceId() })
let requestController: AbortController | null = null
const active = ref(true)
let refreshRequestedKey = ''
const nextAnalysisRetryAt = ref(0)

const analysisDataVersion = computed(() => {
  if (!props.dataVersion) return ''
  return `${props.dataVersion}.${props.summaryDataVersion || props.dataVersion}`
})

function queryScope() {
  return JSON.stringify([deviceId.value, props.reportType, props.reportDate, props.periodStart, props.periodEnd, props.summaryPeriodStart, props.summaryPeriodEnd, props.versionCheckEnabled, props.workshopScope])
}

function requestKey() {
  return JSON.stringify([
    deviceId.value,
    props.reportType,
    props.reportDate,
    props.periodStart,
    props.periodEnd,
    props.summaryPeriodStart,
    props.summaryPeriodEnd,
    props.versionCheckEnabled,
    analysisDataVersion.value,
    props.workshopScope,
  ])
}

function requestReportRefresh(targetKey: string) {
  if (targetKey !== requestKey() || refreshRequestedKey === targetKey) return
  refreshRequestedKey = targetKey
  error.value = '报表数据已更新，正在同步后重新分析…'
  emit('refresh-report')
}

const checking = computed(() => active.value && props.ready && !!props.reportDate && props.versionCheckEnabled)
const source = useQuery({
  queryKey: computed(() => ['analysis-version', requestKey(), checking.value]),
  enabled: checking, initialData: null, staleTime: Infinity,
  refetchInterval: REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL,
  queryFn: async ({ signal }) => {
    if (loading.value || !analysisDataVersion.value || document.visibilityState !== 'visible') return null
    if (!analysis.value) {
      if (refreshRequestedKey === requestKey()) {
        refreshRequestedKey = ''
        requestReportRefresh(requestKey())
      }
      return null
    }
    return getAnalysisVersion({ reportType: props.reportType, reportDate: props.reportDate }, { signal })
  },
}, queryClient)
watch(source.data, value => {
  if (checking.value && value?.data_version && value.data_version !== analysisDataVersion.value) requestReportRefresh(requestKey())
})
watch(source.error, failure => { if (failure) console.warn('智能分析版本检查失败', failure) })

function analysisFailure(caught: unknown, targetKey: string) {
  const exception = toError(caught)
  if (exception.status === 409) requestReportRefresh(targetKey)
  else {
    error.value = exception.message
    if (exception.status === 503) nextAnalysisRetryAt.value = Date.now() + (exception.retryAfterMs || 60_000)
  }
}

async function loadAnalysis(force = false, targetKey = requestKey(), missing = false) {
  const latestOnly = props.versionCheckEnabled && !force && !missing
  if (!active.value || !deviceId.value || !props.reportDate
      || (!props.ready && !(latestOnly && props.prefetchLatest))) return
  const scope = queryScope()
  requestController?.abort()
  requestController = new AbortController()
  const signal = requestController.signal
  const isCurrent = () => !signal.aborted && scope === queryScope()
  activeRequestKey.value = targetKey
  readingLatest.value = latestOnly
  error.value = ''
  try {
    const generate = () => analyzeReport({
      reportType: props.reportType,
      reportDate: props.reportDate,
      periodStart: props.periodStart || undefined,
      periodEnd: props.periodEnd || undefined,
      summaryPeriodStart: props.summaryPeriodStart || undefined,
      summaryPeriodEnd: props.summaryPeriodEnd || undefined,
      dataVersion: analysisDataVersion.value || undefined,
      workshopScope: props.workshopScope,
      force,
    }, { signal })
    let result = latestOnly ? await getLatestAnalysis({
      reportType: props.reportType,
      reportDate: props.reportDate,
    }, { signal }) : await generate()
    if (!isCurrent()) return
    if (latestOnly) checkedCacheScope = scope
    if (latestOnly && !result && !analysis.value && props.ready) {
      readingLatest.value = false
      result = await generate()
    }
    if (isCurrent() && targetKey === requestKey()) {
      if (result?.status === 'success' && result.mode === 'model' && (!latestOnly || !analysis.value?.generated_at || !result.generated_at
          || result.generated_at >= analysis.value.generated_at)) analysis.value = result
      if (props.ready) displayedRequestKey = targetKey
      if (analysis.value) displayedScope = scope
      nextAnalysisRetryAt.value = 0
    }
  } catch (caught) {
    const exception = toError(caught)
    if (isCurrent() && exception.name !== 'AbortError') {
      analysisFailure(exception, targetKey)
    }
  } finally {
    if (!signal.aborted) {
      readingLatest.value = false
      activeRequestKey.value = ''
      requestController = null
    }
  }
}

const poll = useQuery({
  queryKey: computed(() => ['analysis-check', requestKey(), active.value]),
  enabled: computed(() => active.value && props.ready && (props.versionCheckEnabled || !!nextAnalysisRetryAt.value)),
  initialData: null, staleTime: Infinity, refetchInterval: REPORT_ANALYSIS_RESULT_CHECK_INTERVAL,
  queryFn: async ({ signal }) => {
    if (document.visibilityState !== 'visible' || loading.value || source.isFetching.value || Date.now() < nextAnalysisRetryAt.value) return null
    const key = requestKey()
    const latest = props.versionCheckEnabled
      ? await getLatestAnalysis({ reportType: props.reportType, reportDate: props.reportDate }, { signal })
      : null
    return { latest, key }
  },
}, queryClient)
watch(poll.data, result => {
  if (!result || !active.value || loading.value || result.key !== requestKey()) return
  if (!result.latest && (!analysis.value || !props.versionCheckEnabled)) {
    loadAnalysis(false, result.key, true).catch(reportAsyncError)
    return
  }
  if (result.latest?.status === 'success' && result.latest.mode === 'model'
      && (!analysis.value?.generated_at || !result.latest.generated_at || result.latest.generated_at >= analysis.value.generated_at)) {
    analysis.value = result.latest
    displayedScope = queryScope()
  }
  error.value = ''
  nextAnalysisRetryAt.value = 0
})
watch(poll.error, failure => { if (failure && active.value) analysisFailure(failure, requestKey()) })

function scheduleAutomaticAnalysis() {
  if (!active.value) return
  const targetKey = requestKey()
  const scope = queryScope()
  if (targetKey !== refreshRequestedKey) refreshRequestedKey = ''
  if (scope !== checkedCacheScope) checkedCacheScope = ''
  if (scope !== displayedScope) {
    analysis.value = null
    displayedRequestKey = ''
  }
  if (!props.ready || !props.reportDate) {
    const canPrefetch = props.versionCheckEnabled && props.prefetchLatest && deviceId.value && props.reportDate
    if (canPrefetch && readingLatest.value && activeRequestKey.value === targetKey) return
    requestController?.abort()
    requestController = null
    activeRequestKey.value = ''
    readingLatest.value = false
    if (scope !== displayedScope) error.value = ''
    if (canPrefetch && !analysis.value && checkedCacheScope !== scope) loadAnalysis(false, targetKey).catch(reportAsyncError)
    return
  }
  if (targetKey === displayedRequestKey || (loading.value && targetKey === activeRequestKey.value)) return

  // The API checks the authoritative source version before it can call the model.
  requestController?.abort()
  requestController = null
  activeRequestKey.value = ''
  if (scope !== displayedScope) nextAnalysisRetryAt.value = 0
  loadAnalysis(false, targetKey).catch(reportAsyncError)
}

function reloadAnalysis() {
  refreshRequestedKey = ''
  return loadAnalysis(true)
}

function retryAnalysis() {
  refreshRequestedKey = ''
  return loadAnalysis(false)
}

watch(
  () => [
    deviceId.value,
    props.reportType,
    props.reportDate,
    props.periodStart,
    props.periodEnd,
    props.summaryPeriodStart,
    props.summaryPeriodEnd,
    props.ready,
    props.dataVersion,
    props.summaryDataVersion,
    props.versionCheckEnabled,
    props.workshopScope,
    props.prefetchLatest,
  ],
  scheduleAutomaticAnalysis,
  { immediate: true },
)

function pauseAnalysis() {
  active.value = false
  requestController?.abort()
  requestController = null
  activeRequestKey.value = ''
  readingLatest.value = false
}

onActivated(() => {
  active.value = true
  scheduleAutomaticAnalysis()
})
onDeactivated(pauseAnalysis)
onBeforeUnmount(() => { pauseAnalysis(); unsubscribeDevice() })
</script>

<template>
  <ReportAnalysis :analysis="analysis" :report-version="analysisDataVersion" :leadership-report="analysisDataVersion && analysis?.data_version === analysisDataVersion ? leadershipReport : null" :loading="loading" :reading-latest="readingLatest" :error="error" :ready="ready" :empty-message="ready ? (versionCheckEnabled ? '正在等待首份成功分析，完成后将自动展示。' : '暂未生成分析') : '等待报表数据'" @reload="reloadAnalysis" @retry="retryAnalysis" />
</template>
