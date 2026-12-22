<script setup lang="ts">
import { computed, onBeforeUnmount, shallowRef, watch } from 'vue'
import { useMutation } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { RouterLink } from 'vue-router'
import type { ProfileCuttingReport, ReportAnalysis as Analysis } from '@/api/generated/types.gen'
import { analyzeProfileCutting } from '@/api/profileCutting.ts'
import { toError } from '@/utils/errors.ts'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'

const props = defineProps<{ report: ProfileCuttingReport; lineId: string; busy: boolean; active: boolean }>()
const emit = defineEmits<{ 'refresh-report': [] }>()
const analysis = shallowRef<Analysis | null>(null)
const { mutateAsync: generate, isPending: loading } = useMutation({
  mutationKey: ['profile-analysis'], retry: false,
  mutationFn: (args: Parameters<typeof analyzeProfileCutting>) => analyzeProfileCutting(...args),
}, queryClient)
const error = shallowRef('')
let controller: AbortController | undefined
let requestedRefresh = ''
const hasData = computed(() => Boolean(props.report.total || props.report.last_sample || props.report.active_count || props.report.exception_count || props.report.summary.activity.utilization !== null))
const ready = computed(() => props.report.analysis_enabled && hasData.value && !props.busy)
const localReading = computed(() => {
  const { summary, trend, granularity } = props.report
  if (!props.report.last_sample && summary.activity.utilization === null && !summary.lot_count) {
    return '区间内无有效采集记录，历史结转任务不代表本期生产。'
  }
  if (!summary.lot_count) return hasData.value
    ? `本期正常完成 ${summary.activity.completed_parts} 件零件，暂无整份原料完工记录。`
    : '所选区间暂无生产记录可供分析。'
  const peak = Math.max(0, ...trend.map(row => row.lot_count))
  const peaks = trend.filter(row => row.lot_count === peak)
  const reading = !peak ? '' : peaks.length === 1
    ? `完工最多的时段为${granularity === 'hour' ? peaks[0].period.slice(11, 16) : peaks[0].period.slice(0, 10)}，共 ${peak} 份。`
    : `有 ${peaks.length} 个时段并列，单时段最多完工 ${peak} 份。`
  return `本期共完工 ${summary.lot_count} 份原料。${reading}${summary.review_count
    ? `其中 ${summary.review_count} 份有待核对指标。` : ''}`
})

async function load(force = false) {
  if (!props.active || !props.report.analysis_enabled || !hasData.value) return
  controller?.abort()
  const request = new AbortController()
  controller = request
  const { start, end, data_version } = props.report
  error.value = ''
  try {
    const result = await generate([props.lineId, { start, end, data_version, force }, request.signal])
    if (!request.signal.aborted) analysis.value = result
  } catch (cause) {
    if (!request.signal.aborted) {
      const failure = toError(cause)
      error.value = failure.message
      const version = `${props.lineId}:${data_version}`
      if (failure.status === 409 && requestedRefresh !== version) {
        requestedRefresh = version
        emit('refresh-report')
      }
    }
  }
}

watch([() => props.lineId, () => props.report.data_version, () => props.report.analysis_enabled], async () => {
  controller?.abort()
  controller = undefined
  analysis.value = null
  error.value = ''
  await load()
}, { immediate: true })
watch(() => props.active, active => {
  if (!active) controller?.abort()
  else if (!analysis.value && !error.value) return load()
})
onBeforeUnmount(() => controller?.abort())
</script>

<template>
  <ReportAnalysis :analysis="analysis" :loading="loading" :ready="ready" :error="error"
    :report-version="report.data_version" :profile-report="report" :empty-message="localReading"
    :action-label="analysis ? '重新分析' : '生成分析'" @reload="load(Boolean(analysis))" @retry="load()">
    <template #fallback>
      <p v-if="!report.analysis_enabled && hasData" class="profile-reading" role="status">
        {{ report.analysis_unavailable_reason || '智能分析模型尚未启用' }}。
        <RouterLink :to="{ name: 'model-usage' }">查看模型配置</RouterLink>
      </p>
      <p v-else-if="error && !analysis" class="profile-reading">{{ localReading }}</p>
    </template>
  </ReportAnalysis>
</template>

<style scoped>
.profile-reading{margin:0;padding:var(--space-4);color:var(--text-color-2)}
.profile-reading a{color:rgb(var(--primary-color))}
</style>
