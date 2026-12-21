<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { FolderOpen } from '@lucide/vue'
import type { PdmStatisticsReport, PdmSummaryTable } from '@/api/generated/types.gen'
import { pdmReportSource } from '@/api/pdmStatistics'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import { useReportSeries } from '@/composables/useReportSeries'
import { clonePdmFilters, type PdmFilters, type PdmOption } from '@/utils/pdmFilters'
import { pdmSelectionTables } from '@/utils/pdmNavigation'
import PdmCompletionChart from './PdmCompletionChart.vue'
import PdmFilterBar from './PdmFilterBar.vue'

const props = defineProps<{ filters: PdmFilters; projects: PdmOption[] }>()
defineEmits<{ openDetails: [table: PdmSummaryTable, report: PdmStatisticsReport] }>()
let defaultProjectId: string | undefined
const draft = ref(clonePdmFilters(props.filters))
const applied = shallowRef(clonePdmFilters(props.filters))

// The profession response already contains every project. Share its cache by date range.
const { data, loading, error, retry } = useReportSeries(() => pdmReportSource({
  ...props.filters, startDate: applied.value.startDate, endDate: applied.value.endDate,
}), () => 0, () => props.projects.length > 0)
const project = computed(() => props.projects.find(item => item.value === applied.value.equipment.projects[0]))
const table = computed(() => data.value && project.value ? pdmSelectionTables(data.value, project.value)[0] : undefined)

watch([data, () => props.projects], ([report, options]) => {
  if (!report || project.value || !options.length) return
  const populated = new Set(report.tables[0]?.rows.filter(row => !row.subtotal && row.total > 0).map(row => row.group_id))
  const first = options.find(option => populated.has(option.value)) ?? options[0]
  defaultProjectId = first.value
  const next = clonePdmFilters(applied.value)
  next.equipment.projects = [first.value]
  applied.value = next
  draft.value.equipment.projects = [first.value]
}, { immediate: true })

function reset() {
  draft.value = clonePdmFilters(props.filters)
  if (defaultProjectId) draft.value.equipment.projects = [defaultProjectId]
  applied.value = clonePdmFilters(draft.value)
}
</script>

<template>
  <section class="panel min-w-0 overflow-hidden [container:pdm-selection/inline-size]" aria-label="单项目统计" :aria-busy="loading">
    <header class="flex flex-wrap items-center gap-3 px-5 py-3">
      <h2 class="flex items-center gap-2 text-base font-semibold">
        <FolderOpen class="size-4 text-primary" />单项目统计
      </h2>
      <span v-if="project" class="min-w-0 flex-1 truncate text-sm text-muted-foreground" :title="project.label">{{ project.label }}</span>
      <span v-if="data && project" class="text-xs text-muted-foreground tabular-nums">{{ data.start_date }} ～ {{ data.end_date }}</span>
      <ReportDataStatus :meta="data?.meta" status-only />
    </header>
    <PdmFilterBar v-model="draft" aria-label="单项目统计筛选" kind="equipment" single-project
      :visible-fields="['projects']" :projects="projects" :querying="loading" @submit="applied = $event" @reset="reset" />
    <ReportPanelState v-if="!projects.length" title="暂无可选项目" />
    <ReportPanelState v-else-if="error" type="error" title="统计查询失败" :message="error" action-label="重新查询" @action="retry()" />
    <ReportPanelState v-else-if="!data" type="loading" class="min-h-96" title="正在读取资料统计" />
    <article v-else-if="table && table.totals.total" class="min-w-0 px-5 pt-4 pb-3">
      <PdmCompletionChart :table="table" opens-details @open-details="$emit('openDetails', table, data)" />
    </article>
    <ReportPanelState v-else title="所选项目在该区间暂无设备资料" />
  </section>
</template>
