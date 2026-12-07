<script setup lang="ts">
import { useReportExport } from '../composables/useReportExport'
import ReportFeedback from '../components/ReportFeedback.vue'
import LeadershipReportView from './LeadershipReportView.vue'

const { exporting, error, progress, retryLabel, exportReport, retryExport } = useReportExport()
</script>

<template>
  <div class="production-report">
    <ReportFeedback v-if="error" type="error" title="导出未完成" :message="error" :action-label="retryLabel" dismissible @action="retryExport" @dismiss="error = ''" />
    <ReportFeedback v-else-if="progress" type="info" title="导出处理中" :message="progress" />
    <LeadershipReportView :exporting="exporting" @export="exportReport" />
  </div>
</template>
