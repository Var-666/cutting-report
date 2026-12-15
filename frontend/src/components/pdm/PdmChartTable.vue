<script setup lang="ts">
import { computed, shallowRef, useId } from 'vue'
import { NAlert, NButton, NDatePicker, NModal } from 'naive-ui'
import PdmCompletionChart from './PdmCompletionChart.vue'
import PdmCompletionPies from './PdmCompletionPies.vue'
import PdmSummaryTable from './PdmSummaryTable.vue'
import { pdmChartRows, pdmDetailCharts, pdmInitialProjectCount } from '../../utils/pdmReport'
import type { PdmPanelData } from '../../utils/pdmReport'
import { validatePdmFilters } from '../../utils/pdmFilters'

const props = defineProps<{ panel: PdmPanelData; loading: boolean; queryError?: string }>()
const emit = defineEmits<{ 'query-period': [startDate: string, endDate: string] }>()
const titleId = useId()
const table = computed(() => props.panel.table)
const projectSelection = computed(() => table.value.key === 'equipment:all:project')
const checkedProjects = shallowRef(new Set<string>())
const selectedProjects = computed(() => new Set(table.value.rows.flatMap(row =>
  row.group_id && checkedProjects.value.has(row.group_id) ? [row.group_id] : [],
)))
const categories = computed(() => pdmDetailCharts(table.value).map(category => {
  if (category.group_label !== '项目') return { category, chart: category }
  const selected = projectSelection.value ? selectedProjects.value : undefined
  const rows = selected?.size
    ? category.rows.filter(row => row.group_id && selected.has(row.group_id))
    : category.rows.slice(0, pdmInitialProjectCount)
  return { category, chart: { ...category, rows } }
}))
const period = computed(() => `${props.panel.filters.dateBasis === 'actual' ? '实际日期' : '计划日期'} · ${props.panel.filters.startDate} ～ ${props.panel.filters.endDate}`)
const openDetail = shallowRef<{ category?: string } | null>(null)
const detailPeriod = shallowRef<[string, string] | null>(null)
const periodError = shallowRef('')
const detailTable = computed(() => {
  const detail = openDetail.value
  if (!detail) return
  const { category } = detail
  if (!category) return table.value
  const totals = pdmChartRows(table.value).find(row => row.category === category)
  if (totals) return { ...table.value, rows: table.value.rows.filter(row => row.category === category), totals }
})
const dialogTitle = computed(() => {
  const detail = openDetail.value
  if (!detail) return ''
  return detail.category ? `${table.value.scope_label} · ${detail.category} · 完整明细` : `${table.value.scope_label} · 全部明细`
})
function openDetails(category?: string) {
  detailPeriod.value = [props.panel.filters.startDate, props.panel.filters.endDate]
  periodError.value = ''
  openDetail.value = { category }
}
function selectPeriod(value: string | [string, string] | null) {
  detailPeriod.value = Array.isArray(value) ? value : null
  periodError.value = ''
}
function submitPeriod() {
  if (props.loading) return
  const [startDate, endDate] = detailPeriod.value ?? ['', '']
  periodError.value = validatePdmFilters({ ...props.panel.filters, startDate, endDate })
  if (!periodError.value) emit('query-period', startDate, endDate)
}
function toggleProject(id: string) {
  const next = new Set(checkedProjects.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  checkedProjects.value = next
}
</script>

<template>
  <section class="panel pdm-chart-table" :aria-labelledby="titleId">
    <header class="panel-title pdm-chart-table__heading">
      <div>
        <h4 :id="titleId">{{ table.scope_label }}</h4><small>{{ period }}</small>
        <small v-if="projectSelection && selectedProjects.size">图表显示已选 {{ selectedProjects.size }} 个项目</small>
      </div>
      <span v-if="loading" role="status" class="pdm-chart-table__updating">正在更新</span>
    </header>
    <div class="pdm-chart-table__body">
      <div v-if="!table.group_label" class="pdm-chart-table__chart">
        <PdmCompletionChart :table="table" opens-details @open-details="openDetails()" />
      </div>
      <template v-else>
        <section v-for="{ category, chart } in categories" :key="category.key" class="pdm-chart-table__chart pdm-chart-table__group" :aria-label="`${category.title}图表`">
          <h5>{{ category.title }}</h5>
          <PdmCompletionChart :table="chart" detail opens-details @open-details="openDetails(category.title)" />
          <PdmCompletionPies :table="category" :selected-projects="projectSelection ? selectedProjects : undefined" />
        </section>
      </template>
    </div>
    <NModal :show="Boolean(detailTable)" preset="card" :title="dialogTitle" :aria-label="dialogTitle"
      :style="{ width: projectSelection ? 'min(1680px, var(--overlay-width-roomy))' : 'min(940px, var(--overlay-width-compact))' }"
      :content-style="{ maxHeight: 'var(--dialog-body-limit)', overflowY: 'auto' }" @update:show="show => { if (!show) openDetail = null }">
      <div v-if="detailTable" class="pdm-chart-table__details">
        <form class="pdm-chart-table__date-query" aria-label="明细时间段筛选" @submit.prevent="submitPeriod">
          <span>{{ panel.filters.dateBasis === 'actual' ? '实际日期' : '计划日期' }}</span>
          <NDatePicker :formatted-value="detailPeriod" type="daterange" value-format="yyyy-MM-dd" format="yyyy-MM-dd"
            clearable start-placeholder="开始日期" end-placeholder="结束日期" :status="periodError ? 'error' : undefined"
            @update:formatted-value="selectPeriod" />
          <NButton attr-type="submit" type="primary" :loading="loading">查询</NButton>
        </form>
        <p v-if="periodError" class="pdm-chart-table__date-error" role="alert">{{ periodError }}</p>
        <NAlert v-else-if="queryError" type="error" title="查询失败">{{ queryError }}，原结果已保留。</NAlert>
        <PdmSummaryTable :table="detailTable" :start-date="panel.filters.startDate" :end-date="panel.filters.endDate" :queried="true"
          :selected-projects="projectSelection ? selectedProjects : undefined" @select="toggleProject" />
      </div>
    </NModal>
  </section>
</template>

<style scoped>
.pdm-chart-table{margin:0;min-width:0;overflow:hidden}
.pdm-chart-table__heading{min-height:var(--panel-heading-height);gap:var(--space-2);padding:var(--space-2) var(--space-4);flex-wrap:wrap}
.pdm-chart-table__heading > div{gap:var(--space-1) var(--space-2);flex-wrap:wrap}
.pdm-chart-table__heading h4,.pdm-chart-table__chart > h5{margin:0;color:var(--text-color-1);font-size:var(--font-body);font-weight:600}
.pdm-chart-table__heading small,.pdm-chart-table__heading .pdm-chart-table__updating{color:var(--text-color-2);font-size:var(--font-auxiliary)}
.pdm-chart-table__body{display:grid;gap:var(--space-4);padding:var(--space-4)}
.pdm-chart-table__group{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--space-4);align-items:center}
.pdm-chart-table__chart{min-width:0;border:var(--border-width) solid var(--theme-border-color);border-radius:var(--card-radius);overflow:hidden}
.pdm-chart-table__chart > h5{padding:var(--space-2) var(--space-3)}
.pdm-chart-table__group{row-gap:0;padding:var(--space-3)}
.pdm-chart-table__group > h5{grid-column:1/-1;padding:0 0 var(--space-2)}
.pdm-chart-table__details{display:grid;gap:var(--space-3)}
.pdm-chart-table__date-query{display:flex;align-items:center;flex-wrap:wrap;gap:var(--space-2);color:var(--text-color-2);font-size:var(--font-control)}
.pdm-chart-table__date-error{margin:0;color:rgb(var(--error-color));font-size:var(--font-control)}
@media (max-width:900px){
  .pdm-chart-table__group{grid-template-columns:minmax(0,1fr)}
}
</style>
