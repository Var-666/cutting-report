<script setup lang="ts">
import type { AnalysisRequest } from '@/types/reports'
import type { PropType } from 'vue'
import ReportAnalysis from './ReportAnalysis.vue'
import { useReportAnalysis } from '@/composables/useReportAnalysis'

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
})
const emit = defineEmits<{ 'refresh-report': [] }>()

const { analysis, analysisDataVersion, loading, readingLatest, error, reloadAnalysis, retryAnalysis } =
  useReportAnalysis(props, () => emit('refresh-report'))
</script>

<template>
  <ReportAnalysis :analysis="analysis" :report-version="analysisDataVersion" :loading="loading" :reading-latest="readingLatest" :error="error" :ready="ready" :empty-message="ready ? (versionCheckEnabled ? '正在等待首份成功分析，完成后将自动展示。' : '暂未生成分析') : '等待报表数据'" @reload="reloadAnalysis" @retry="retryAnalysis" />
</template>
