<script setup lang="ts">
import type { WeldingAnalysis, WeldingReport } from '../types/welding'
import { computed, shallowRef, watch } from 'vue'
import { reportAsyncError } from '../api/browserObservations'
import { analyzeWelding, getLatestWeldingAnalysis } from '../api/welding'
import { toError } from '../utils/errors'
import ReportAnalysis from './ReportAnalysis.vue'

const props = defineProps<{ report: WeldingReport<'jobs'>; lineId: string; busy: boolean }>()
type RequestKind = 'latest' | 'generate'

const analysis = shallowRef<WeldingAnalysis | null>(null)
const loading = shallowRef<RequestKind | null>(null)
const error = shallowRef('')
const version = computed(() => props.report.summary.job_count ? props.report.data_version : '')
const ready = computed(() => Boolean(version.value) && !props.busy)
let controller: AbortController | undefined
let retryKind: RequestKind = 'generate'

function cancel() {
  controller?.abort()
  controller = undefined
  loading.value = null
}

async function load(kind: RequestKind) {
  const targetVersion = version.value
  if (!targetVersion || loading.value || (kind === 'generate' && !ready.value)) return
  const request = controller = new AbortController()
  const query = props.report.query
  loading.value = kind
  error.value = ''
  try {
    const run = kind === 'latest' ? getLatestWeldingAnalysis : analyzeWelding
    const result = await run('jobs', query, targetVersion, request.signal, props.lineId)
    if (!request.signal.aborted && version.value === targetVersion && result) analysis.value = result
  } catch (caught) {
    const failure = toError(caught)
    if (!request.signal.aborted && version.value === targetVersion && failure.name !== 'AbortError') {
      retryKind = kind
      error.value = failure.message
    }
  } finally {
    if (controller === request) {
      controller = undefined
      loading.value = null
    }
  }
}

watch(version, (value, _previous, onCleanup) => {
  onCleanup(cancel)
  error.value = ''
  if (value) load('latest').catch(reportAsyncError)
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
    :empty-message="version ? '点击生成分析，查看当前报表的生产概况与数据关注点。' : '当前条件下暂无可分析的焊接作业。'"
    @reload="load('generate')"
    @retry="load(retryKind)"
  />
</template>
