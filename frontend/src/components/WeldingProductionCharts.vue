<script setup lang="ts">
import type { WeldingReport } from '../types/welding'
import { computed, shallowRef, useId } from 'vue'
import { NRadioButton, NRadioGroup, useThemeVars } from 'naive-ui'
import { weldingProcessOption, weldingProductionTrendOption, type WeldingProductionMetric } from '../utils/weldingChartOptions'
import { weldingProcessRows } from '../utils/weldingReport'
import ReportPanelState from './ReportPanelState.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import WeldingChart from './WeldingChart.vue'

const { report } = defineProps<{ report: WeldingReport<'jobs'> }>()
const vars = useThemeVars()
const id = useId()
const metric = shallowRef<WeldingProductionMetric>('weld_length_m')
const chartLabel = computed(() => metric.value === 'weld_length_m' ? '每日焊接长度' : '每日焊接件数')
const metricTheme = {
  buttonBorderColor: 'transparent', buttonBorderColorActive: 'transparent',
  buttonColor: 'transparent', buttonColorActive: 'rgb(var(--primary-color) / .12)',
}
const countColor = computed(() => vars.value.primaryColor === vars.value.successColor ? vars.value.textColor2 : vars.value.successColor)
const trend = computed(() => weldingProductionTrendOption(report.daily, vars.value, metric.value))
const devices = computed(() => report.device_distribution
  .filter(row => row.device_no !== null && row.weld_length_m > 0)
  .sort((a, b) => b.weld_length_m - a.weld_length_m))
const ranked = computed(() => devices.value.slice(0, 8))
const deviceTitle = computed(() => {
  const title = report.meta.pending_metrics.device_distribution ? '已返回设备焊接长度排行' : '设备焊接长度排行'
  return devices.value.length > ranked.value.length ? `${title}（前 ${ranked.value.length} 台）` : title
})
const processes = computed(() => {
  const { primaryColor, errorColor, warningColor, textColor3 } = vars.value
  const palette = [primaryColor, countColor.value, warningColor, errorColor, textColor3]
  return weldingProcessRows(report.summary).flatMap((row, index) => row.length !== null && row.length > 0
    ? [{ ...row, length: row.length, color: palette[index] }] : [])
})
const processTotal = computed(() => processes.value.reduce((total, row) => total + row.length, 0))
const processChart = computed(() => weldingProcessOption(processes.value, processes.value.map(row => row.color), false))
const formatLength = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format
const formatShare = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 }).format
const processTotalLabel = computed(() => formatLength(processTotal.value))
</script>

<template>
  <div v-if="report.daily.length" class="production-charts">
    <ReportTrendPanel class="production-trend" title="每日焊接趋势" :chart-label="chartLabel" :height="260" has-data :show-table="false">
      <template #actions>
        <NRadioGroup v-model:value="metric" :theme-overrides="metricTheme" class="metric-selector" size="small" aria-label="每日趋势指标">
          <NRadioButton value="weld_length_m"><span class="metric-choice">区间焊接长度 <strong>{{ formatLength(report.summary.weld_length_m) }} <small>m</small></strong></span></NRadioButton>
          <NRadioButton value="involved_part_count"><span class="metric-choice">区间焊接件数 <strong>{{ report.summary.involved_part_count }} <small>件</small></strong></span></NRadioButton>
        </NRadioGroup>
      </template>
      <template #chart><WeldingChart :option="trend" :label="chartLabel" aria-hidden="true" /></template>
    </ReportTrendPanel>

    <section class="panel breakdown" :aria-labelledby="id + '-devices'">
      <header class="panel-title"><h2 :id="id + '-devices'">{{ deviceTitle }}</h2></header>
      <ul v-if="ranked.length" class="device-bars">
        <li v-for="row in ranked" :key="row.device_no!">
          <span>设备 {{ row.device_no }}</span>
          <div class="bar-track" aria-hidden="true"><span :style="{ width: (row.weld_length_m / ranked[0].weld_length_m * 100) + '%' }" /></div>
          <strong>{{ formatLength(row.weld_length_m) }} <small>m</small></strong>
        </li>
      </ul>
      <ReportPanelState v-else title="暂无有效设备焊接长度" />
    </section>

    <section class="panel breakdown" :aria-labelledby="id + '-processes'">
      <header class="panel-title"><h2 :id="id + '-processes'">焊接工艺长度占比</h2></header>
      <div v-if="processes.length" class="process-breakdown">
        <div class="process-donut">
          <WeldingChart :option="processChart" label="焊接工艺长度占比" aria-hidden="true" />
          <div class="process-total">
            <span>合计 <small>(m)</small></span>
            <strong :title="`${processTotalLabel} m`">{{ processTotalLabel }}</strong>
          </div>
        </div>
        <ul class="process-list">
          <li v-for="row in processes" :key="row.key">
            <span><i :style="{ backgroundColor: row.color }" aria-hidden="true" />{{ row.name }}</span>
            <strong>{{ formatLength(row.length) }} <small>m</small></strong>
            <span>{{ formatShare(row.length / processTotal) }}</span>
          </li>
        </ul>
      </div>
      <ReportPanelState v-else title="暂无有效工艺焊接长度" />
    </section>
  </div>
  <ReportPanelState v-else title="当前条件暂无趋势数据" message="可调整日期、设备或项目后查询。" />
</template>

<style scoped>
.production-charts { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.05fr); gap:var(--space-3); }
.production-charts > .panel { min-width:0; margin:0; border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); overflow:hidden; }
.production-trend { grid-column:1 / -1; }
.production-trend :deep(.report-trend-panel__chart) { border:0; background:transparent; }
.production-trend :deep(.report-trend-panel__content) { padding:var(--space-2) var(--space-4) var(--space-3); }
.metric-selector { padding:2px; border-radius:var(--theme-border-radius); background:rgb(var(--primary-color) / .04); }
.metric-choice { display:inline-flex; align-items:baseline; gap:var(--space-2); font-size:var(--font-auxiliary); font-weight:500; }
.metric-choice strong,.device-bars strong,.process-list strong,.process-total strong { color:var(--text-color-1); font-variant-numeric:tabular-nums; font-weight:650; white-space:nowrap; }
.production-charts small { color:var(--text-color-3); font-size:var(--font-auxiliary); font-weight:400; }
.breakdown { display:flex; flex-direction:column; }
.breakdown > .panel-title { min-height:44px; padding:var(--space-2) var(--space-4); }
.device-bars,.process-list { display:grid; align-content:center; gap:var(--space-2); margin:0; list-style:none; }
.device-bars { flex:1; padding:var(--space-4); }
.device-bars li { display:grid; grid-template-columns:72px minmax(0,1fr) 80px; align-items:center; gap:var(--space-3); min-height:22px; }
.device-bars strong,.process-list strong,.process-list li > span:last-child { text-align:right; }
.bar-track { height:8px; border-radius:4px; background:rgb(var(--primary-color) / .09); overflow:hidden; }
.bar-track > span { display:block; height:100%; border-radius:inherit; background:rgb(var(--primary-color)); }
.process-breakdown { flex:1; display:grid; grid-template-columns:144px minmax(0,max-content); align-items:center; justify-content:center; gap:var(--space-6); padding:var(--space-4); min-height:170px; }
.process-donut { position:relative; height:144px; }
.process-donut :deep(.welding-chart) { min-height:0; }
.process-total { position:absolute; inset:0; display:grid; align-content:center; grid-template-columns:minmax(0,1fr); width:96px; margin-inline:auto; gap:var(--space-1); text-align:center; pointer-events:none; }
.process-total > span,.process-list li > span:last-child { color:var(--text-color-3); font-size:var(--font-auxiliary); font-variant-numeric:tabular-nums; }
.process-total strong { font-size:var(--font-section-title); overflow:hidden; text-overflow:ellipsis; pointer-events:auto; }
.process-list { grid-template-columns:max-content max-content max-content; column-gap:var(--space-3); padding:0; }
.process-list li { display:grid; grid-column:1/-1; grid-template-columns:subgrid; align-items:center; min-height:20px; }
.process-list li > span:first-child { min-width:0; white-space:nowrap; }
.process-list i { display:inline-block; width:8px; height:8px; margin-inline-end:var(--space-2); border-radius:50%; }
</style>
