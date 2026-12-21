<script setup lang="ts">
import { computed } from 'vue'
import type { PdmStatisticsReport, PdmSummaryTable } from '@/api/generated/types.gen'
import type { PdmDocumentKind, PdmOption } from '@/utils/pdmFilters'
import { pdmProjectCharts } from '@/utils/pdmNavigation'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import PdmCompletionChart from './PdmCompletionChart.vue'

const props = defineProps<{ report: PdmStatisticsReport; kind: PdmDocumentKind; selected: PdmOption[] }>()
const emit = defineEmits<{ openDetails: [table: PdmSummaryTable] }>()
const categories = computed(() => pdmProjectCharts(props.report, props.kind, props.selected))
// Reserve space for both bars and the value axis. The last row is the total.
const plotWidth = computed(() => ((categories.value[0]?.rows.length ?? 1) - 1) * 84 + 88)
</script>

<template>
  <ReportPanelState v-if="!categories.length" title="所选区间暂无项目资料" />
  <div v-else class="project-grid grid min-w-0 grid-cols-2 gap-4 p-4" :style="{ '--plot-width': plotWidth + 'px' }">
    <article v-for="chart in categories" :key="chart.key" class="min-w-0 overflow-hidden rounded-xl border bg-card">
      <header class="flex items-center justify-between gap-3 px-4 pt-4">
        <h3 class="text-sm font-semibold">{{ chart.title }}</h3>
        <span class="shrink-0 text-xs text-muted-foreground tabular-nums">已完成
          <strong class="text-foreground">{{ chart.totals.completed }}</strong> / {{ chart.totals.total }}
        </span>
      </header>
      <div class="project-plot overflow-x-auto">
        <PdmCompletionChart :table="chart" detail opens-details style="min-width: var(--plot-width)"
          @open-details="emit('openDetails', chart)" />
      </div>
    </article>
  </div>
</template>

<style scoped>
.project-plot :deep(.report-chart) { height: 300px; }
@container pdm-selection (max-width: 54rem) {
  .project-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
