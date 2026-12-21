<script setup lang="ts">
import { LoaderCircle } from '@lucide/vue'
import { computed, ref, useId } from 'vue'
import ReportPanelState from './ReportPanelState.vue'

const props = defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  note: { type: String, default: '' },
  chartLabel: { type: String, default: '' },
  showChart: { type: Boolean, default: true },
  showTable: { type: Boolean, default: true },
  fitTableContent: { type: Boolean, default: false },
  height: { type: Number, default: 300 },
  summaryTableRows: Number,
  loading: Boolean,
  empty: Boolean,
  error: { type: String, default: '' },
  hasData: Boolean,
  loadingTitle: { type: String, default: '正在读取报表数据' },
  loadingMessage: { type: String, default: '' },
  emptyTitle: { type: String, default: '当前条件下暂无数据' },
  emptyMessage: { type: String, default: '可以调整统计区间或筛选条件后重新查询。' },
  errorTitle: { type: String, default: '等待报表数据' },
  retryLabel: { type: String, default: '重新查询' },
})

defineEmits<{ retry: [] }>()

const titleId = useId()
const chartElement = ref<HTMLElement | null>(null)
const panelHeight = computed(() => props.summaryTableRows
  // Reserve the summary row, header, and the borders of both table containers.
  ? `calc(${props.summaryTableRows + 1} * var(--table-row-height) + var(--report-summary-header-height) + 4px)`
  : props.fitTableContent && !props.showChart && props.hasData ? 'auto'
    : `${props.height}px`)
const state = computed<{ type: 'error' | 'loading' | 'empty'; title: string; message: string; actionLabel: string } | null>(() => {
  if (props.error && !props.hasData) return { type: 'error', title: props.errorTitle, message: props.error, actionLabel: props.retryLabel }
  if (props.loading && !props.hasData) return { type: 'loading', title: props.loadingTitle, message: props.loadingMessage, actionLabel: '' }
  if (props.empty && !props.hasData) return { type: 'empty', title: props.emptyTitle, message: props.emptyMessage, actionLabel: '' }
  return null
})

defineExpose({ getChartElement: () => chartElement.value })
</script>

<template>
  <section class="panel report-trend-panel" :class="{ 'report-trend-panel--summary-rows': summaryTableRows }"
    :style="{ '--report-trend-height': panelHeight }" :aria-labelledby="titleId">
    <header class="panel-title report-trend-panel__heading">
      <div><h2 :id="titleId">{{ title }}</h2><small v-if="subtitle">{{ subtitle }}</small></div>
      <p v-if="loading && hasData" class="report-trend-panel__activity" role="status"><LoaderCircle class="size-4 animate-spin" aria-hidden="true" />正在更新</p>
      <p v-else-if="note">{{ note }}</p>
      <slot name="actions" />
    </header>
    <slot name="summary" />
    <div class="report-trend-panel__body">
      <div
        class="report-trend-panel__content"
        :class="{
          'report-trend-panel__content--table-only': !showChart,
          'report-trend-panel__content--chart-only': !showTable,
          'report-trend-panel__content--fit-table': fitTableContent,
          'is-obscured': state,
        }"
        :aria-hidden="state ? 'true' : undefined"
      >
        <div v-if="showChart" ref="chartElement" class="report-trend-panel__chart" role="img" :aria-label="chartLabel"><slot name="chart" /></div>
        <div v-if="showTable" class="report-trend-panel__table"><slot name="table" /></div>
      </div>
      <ReportPanelState v-if="state" v-bind="state" class="report-trend-panel__state" @action="$emit('retry')" />
    </div>
    <slot name="footer" />
  </section>
</template>

<style scoped>
.report-trend-panel { --report-panel-padding:var(--space-4); border-radius:var(--report-panel-radius); margin-bottom:var(--report-panel-margin,var(--space-4)); overflow:hidden; container:report-panel / inline-size; }
.report-trend-panel > :slotted(.report-data-status--summary) { padding:0 var(--report-panel-padding) var(--space-3); }
.report-trend-panel__heading { min-height:var(--panel-heading-height); gap:var(--space-2) var(--space-4); padding:var(--space-2) var(--report-panel-padding); flex-wrap:wrap; }
.report-trend-panel__heading > div { min-width:0; flex-wrap:wrap; gap:var(--space-1) var(--space-2); }
.report-trend-panel__heading h2 { min-width:0; overflow-wrap:anywhere; line-height:24px; }
.report-trend-panel__heading small { color:var(--muted-foreground); font-size:var(--font-auxiliary); }
.report-trend-panel__heading > p { display:block; margin:0; }
.report-trend-panel__heading > .report-trend-panel__activity{display:flex;align-items:center;gap:var(--space-2);color:var(--muted-foreground);font-weight:500}
.report-trend-panel__body{display:grid;min-height:var(--report-trend-height)}
.report-trend-panel__content { grid-area:1/1; display:grid; grid-template-columns:minmax(0,2fr) minmax(0,3fr); gap:var(--space-4); align-items:stretch; padding:var(--report-panel-padding); }
.report-trend-panel__content.is-obscured{visibility:hidden;pointer-events:none}
.report-trend-panel__state{grid-area:1/1;z-index:2;margin:var(--report-panel-padding);border:var(--border-width) solid var(--theme-border-color);border-radius:var(--card-radius)}
.report-trend-panel__content--table-only,.report-trend-panel__content--chart-only { grid-template-columns:minmax(0,1fr); }
.report-trend-panel__chart,.report-trend-panel__table { min-width:0; height:var(--report-trend-height); background:rgb(var(--container-bg-color)); }
.report-trend-panel__chart { width:100%; border:0; }
.report-trend-panel__table { border:var(--border-width) solid var(--theme-border-color); max-height:var(--report-trend-height); overflow-x:hidden; overflow-y:auto; scrollbar-gutter:stable; }
.report-trend-panel--summary-rows { --report-summary-header-height:34px; }
.report-trend-panel--summary-rows .report-trend-panel__table :deep([data-slot="table-head"]) { height:var(--report-summary-header-height); }
.report-trend-panel__content--fit-table .report-trend-panel__table { height:auto; max-height:none; overflow-x:hidden; overflow-y:visible; scrollbar-gutter:auto; }
@media (min-width:901px) and (max-height:900px) {
  .report-trend-panel__body:has(.report-trend-panel__content--chart-only) { --report-trend-height:var(--chart-height); }
  .report-trend-panel__content { padding:var(--space-3); }
}
@media (max-width:900px) { .report-trend-panel__content { grid-template-columns:1fr; gap:var(--space-4); }.report-trend-panel__table { height:auto; max-height:420px; } }
@media (max-width:560px) { .report-trend-panel { --report-panel-padding:var(--space-3); margin-bottom:var(--space-6); }.report-trend-panel__chart { height:var(--trend-chart-height); } }
@container report-panel (max-width:720px) {
  .report-trend-panel__body > .report-trend-panel__content { grid-template-columns:minmax(0,1fr); }
}
</style>
