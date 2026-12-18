<script setup lang="ts">
import { useReportExport } from '../composables/useReportExport'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import EnergyPeriodReportView from './EnergyPeriodReportView.vue'

const { exporting, error, retryLabel, exportReport, retryExport } = useReportExport()
</script>

<template>
  <ReportFeedback v-if="error" type="error" title="导出未完成" :message="error" :action-label="retryLabel" dismissible @action="retryExport" @dismiss="error = ''" />
  <EnergyPeriodReportView :exporting="exporting" @export="exportReport" />
</template>
