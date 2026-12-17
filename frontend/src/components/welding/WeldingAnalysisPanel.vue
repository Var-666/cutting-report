<script setup lang="ts">
import type { WeldingAnalysis, WeldingAnalysisReport } from '@/types/welding'
import { computed, shallowRef, watch } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { reportAsyncError } from '@/api/browserObservations'
import { REPORT_ANALYSIS_RESULT_CHECK_INTERVAL } from '@/api/reportRequests'
import { reportToday } from '@/api/reportDates'
import { analyzeWelding, getLatestWeldingAnalysis } from '@/api/welding'
import { toError } from '@/utils/errors'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'

const props = defineProps<{ report: WeldingAnalysisReport; lineId: string; busy: boolean; active: boolean }>()
const emit = defineEmits<{ 'refresh-report': [] }>()
const analysis = shallowRef<WeldingAnalysis | null>(null)
const error = shallowRef('')
const version = computed(() => props.report.summary.job_count ? props.report.data_version : '')
const ready = computed(() => Boolean(version.value) && !props.busy)
let requestedRefresh = ''
const retryAt = shallowRef(0)
const modelEnabled = computed(() => props.report.meta.analysis_enabled)
const currentDefault = computed(() => {
  const query = props.report.query
  return query.start === reportToday() && query.end === query.start && !query.project_no
    && query.device_no == null && !query.anomalies_only
})

const key = computed(() => {
  const { start, end, device_no, project_no, anomalies_only } = props.report.query
  return ['welding-analysis', props.lineId, start, end, device_no, project_no, anomalies_only, version.value, modelEnabled.value]
})
const { mutateAsync, isPending: generating } = useMutation({
  mutationKey: ['welding-analysis', 'generate'], retry: false,
  mutationFn: (args: Parameters<typeof analyzeWelding>) => analyzeWelding(...args),
}, queryClient)
const latest = useQuery({
  queryKey: key,
  enabled: computed(() => props.active && !!version.value),
  staleTime: REPORT_ANALYSIS_RESULT_CHECK_INTERVAL, gcTime: REPORT_ANALYSIS_RESULT_CHECK_INTERVAL,
  refetchInterval: computed(() => !generating.value && currentDefault.value && modelEnabled.value
    ? Math.max(REPORT_ANALYSIS_RESULT_CHECK_INTERVAL, retryAt.value - Date.now()) : false),
  queryFn: ({ signal }) => getLatestWeldingAnalysis('jobs', props.report.query, version.value, signal, props.lineId),
}, queryClient)
let generation: AbortController | undefined
function failed(cause: unknown) {
  const failure = toError(cause)
  if (failure.status === 503) retryAt.value = Date.now() + (failure.retryAfterMs || 60_000)
  if (failure.status === 409 && requestedRefresh !== version.value) {
    requestedRefresh = version.value
    emit('refresh-report')
  } else error.value = failure.message
}
async function generate(force = false) {
  if (!props.active || !ready.value || generating.value) return
  if (latest.isFetching.value) queryClient.cancelQueries({ queryKey: key.value, exact: true }).catch(reportAsyncError)
  const request = generation = new AbortController()
  error.value = ''
  try {
    const value = await mutateAsync(['jobs', props.report.query, version.value, request.signal, props.lineId, force])
    if (!request.signal.aborted) {
      analysis.value = value
      queryClient.setQueryData(key.value, value)
    }
  } catch (caught) {
    if (!request.signal.aborted) failed(caught)
  }
}
watch([version, () => props.active, modelEnabled], (_, __, onCleanup) => {
  const queryKey = key.value
  onCleanup(() => {
    generation?.abort()
    if (latest.isFetching.value) queryClient.cancelQueries({ queryKey, exact: true, predicate: query => query.getObserversCount() <= 1 }).catch(reportAsyncError)
  })
  error.value = ''
  retryAt.value = 0
}, { immediate: true })
watch(latest.error, failure => { if (failure && props.active) failed(failure) })
watch([latest.data, latest.dataUpdatedAt], ([value]) => {
  if (value === undefined || !props.active) return
  error.value = ''
  retryAt.value = 0
  if (value === analysis.value && value) return
  if (value) analysis.value = value
  if (modelEnabled.value && (!analysis.value || !currentDefault.value && analysis.value.data_version !== version.value)) {
    return generate()
  }
}, { immediate: true })
</script>

<template>
  <ReportAnalysis
    :analysis="analysis"
    :welding-report="report"
    :loading="generating || latest.isFetching.value"
    :reading-latest="latest.isFetching.value"
    :ready="ready"
    :error="error"
    :show-metrics="false"
    :action-label="analysis ? '重新分析' : '生成分析'"
    :empty-message="version ? (modelEnabled ? '正在等待首份成功分析，完成后自动展示。' : '点击生成分析，查看当前报表的生产概况与数据关注点。') : '当前条件下暂无可分析的焊接作业。'"
    @reload="generate(!!analysis)"
    @retry="latest.error.value ? latest.refetch() : generate(!!analysis)"
  />
</template>
