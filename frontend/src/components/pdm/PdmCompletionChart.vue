<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import { computed } from 'vue'
import { use } from 'echarts/core'
import { LabelLayout } from 'echarts/features'
import ReportChart from '@/components/reports/ReportChart.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import type { PdmSummaryTable } from '../../api/generated/types.gen'
import { pdmChartRows, pdmCompletionChartOption } from '../../utils/pdmReport'

use([LabelLayout])
const props = defineProps<{ table: PdmSummaryTable; detail?: boolean; opensDetails?: boolean }>()
const emit = defineEmits<{ openDetails: [] }>()
const theme = useChartPalette()
const rows = computed(() => pdmChartRows(props.table, props.detail))
const hasData = computed(() => rows.value.some(row => row.total > 0))
const option = computed(() => pdmCompletionChartOption(props.table, {
  onTime: theme.value.successColor, total: theme.value.infoColor, text: theme.value.textColor2,
  border: theme.value.borderColor, divider: theme.value.dividerColor,
}, props.detail))
const chartLabel = computed(() => `${props.table.title} · ${props.table.scope_label}：按时完成率与总完成率柱状图`)
function openDetails(event?: KeyboardEvent) {
  if (!props.opensDetails) return
  event?.preventDefault()
  emit('openDetails')
}
</script>

<template>
  <div class="pdm-completion-chart__scroll" :class="{ 'pdm-completion-chart__open': opensDetails }"
    :role="opensDetails ? 'button' : 'region'" :aria-haspopup="opensDetails ? 'dialog' : undefined"
    :aria-label="opensDetails ? `${chartLabel}，查看完整明细` : `${table.title}完成率图表`" tabindex="0"
    @click="openDetails()" @keydown.enter.self="openDetails($event)" @keydown.space.self="openDetails($event)">
    <ReportChart v-if="hasData" :option="option" :label="chartLabel" />
    <ReportPanelState v-else class="pdm-completion-chart__empty" type="empty" title="当前条件下暂无可统计文档" />
  </div>
</template>

<style scoped>
.pdm-completion-chart__scroll{min-width:0}
.pdm-completion-chart__open{cursor:pointer}
.pdm-completion-chart__scroll:focus-visible{outline:var(--focus-ring-width) solid rgb(var(--primary-color));outline-offset:calc(-1 * var(--focus-ring-offset))}
.pdm-completion-chart__scroll :deep(.report-chart){height:380px}
.pdm-completion-chart__empty{min-height:300px}
</style>
