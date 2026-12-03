<script setup lang="ts">
import type { WeldingAnalysis, WeldingAnalysisReport } from '../types/welding'
import { computed, shallowRef, watch } from 'vue'
import { reportAsyncError } from '../api/browserObservations'
import { REPORT_ANALYSIS_RESULT_CHECK_INTERVAL } from '../api/reportRequests'
import { reportToday } from '../api/reportDates'
import { analyzeWelding, getLatestWeldingAnalysis } from '../api/welding'
import { toError } from '../utils/errors'
import ReportAnalysis from './ReportAnalysis.vue'

const props = defineProps<{ report: WeldingAnalysisReport; lineId: string; busy: boolean; active: boolean }>()
const emit = defineEmits<{ 'refresh-report': [] }>()
type RequestKind = 'latest' | 'generate'

const analysis = shallowRef<WeldingAnalysis | null>(null)
const loading = shallowRef<RequestKind | null>(null)
const error = shallowRef('')
const version = computed(() => props.report.summary.job_count ? props.report.data_version : '')
const ready = computed(() => Boolean(version.value) && !props.busy)
let controller: AbortController | undefined
let retryKind: RequestKind = 'generate'
let poll: ReturnType<typeof setTimeout> | undefined
let requestedRefresh = ''
let retryAt = 0
const modelEnabled = computed(() => props.report.meta.analysis_enabled)
const currentDefault = computed(() => {
  const query = props.report.query
  return query.start === reportToday() && query.end === query.start && !query.project_no
    && query.device_no == null && !query.anomalies_only
})

function cancel() {
  clearTimeout(poll)
  controller?.abort()
  controller = undefined
  loading.value = null
}

function scheduleLatest() {
  if (!currentDefault.value || !modelEnabled.value) return
  poll = setTimeout(() => {
    if (document.visibilityState !== 'visible') {
      scheduleLatest()
      return
    }
    load('latest', !analysis.value).catch(reportAsyncError)
  }, Math.max(REPORT_ANALYSIS_RESULT_CHECK_INTERVAL, retryAt - Date.now()))
}

async function load(kind: RequestKind, generateIfMissing = false) {
  const targetVersion = version.value
  if (!props.active || !targetVersion || (kind === 'generate' && !ready.value)) return
  if (loading.value === 'generate' || (loading.value && kind === 'latest')) return
  cancel()
  const request = controller = new AbortController()
  const query = props.report.query
  const isCurrent = () => controller === request && version.value === targetVersion
  let stage = kind
  loading.value = stage
  error.value = ''
  try {
    const args = ['jobs', query, targetVersion, request.signal, props.lineId] as const
    let result = kind === 'latest' ? await getLatestWeldingAnalysis(...args)
      : await (analysis.value ? analyzeWelding(...args, true) : analyzeWelding(...args))
    if (!isCurrent()) return
    if (result) analysis.value = result
    retryAt = 0
    if (kind === 'latest' && generateIfMissing && modelEnabled.value
        && (!analysis.value || !currentDefault.value && analysis.value.data_version !== targetVersion)) {
      stage = 'generate'
      loading.value = stage
      result = await analyzeWelding(...args)
      if (isCurrent()) analysis.value = result
    }
  } catch (caught) {
    const failure = toError(caught)
    if (isCurrent() && failure.name !== 'AbortError') {
      retryKind = stage
      if (failure.status === 503) retryAt = Date.now() + (failure.retryAfterMs || 60_000)
      if (failure.status === 409 && requestedRefresh !== targetVersion) {
        requestedRefresh = targetVersion
        emit('refresh-report')
      } else {
        error.value = failure.message
      }
    }
  } finally {
    if (controller === request) {
      controller = undefined
      loading.value = null
      scheduleLatest()
    }
  }
}

watch([version, () => props.active, modelEnabled], ([value, active], _previous, onCleanup) => {
  onCleanup(cancel)
  retryAt = 0
  error.value = ''
  if (requestedRefresh !== value) requestedRefresh = ''
  if (value && active) load('latest', true).catch(reportAsyncError)
}, { immediate: true })
</script>

<template>
  <ReportAnalysis
    :analysis="analysis"
    :welding-report="report"
    :loading="loading !== null"
    :reading-latest="loading === 'latest'"
    :ready="ready"
    :error="error"
    :show-metrics="false"
    :action-label="analysis ? '重新分析' : '生成分析'"
    :empty-message="version ? (modelEnabled ? '正在等待首份成功分析，完成后自动展示。' : '点击生成分析，查看当前报表的生产概况与数据关注点。') : '当前条件下暂无可分析的焊接作业。'"
    @reload="load('generate')"
    @retry="load(retryKind)"
  />
</template>
