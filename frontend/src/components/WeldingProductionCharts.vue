<script setup lang="ts">
import type { WeldingReport } from '../types/welding'
import { computed, shallowRef, useId, watch } from 'vue'
import { NRadioButton, NRadioGroup, useThemeVars } from 'naive-ui'
import { reportAsyncError } from '../api/browserObservations'
import { offsetReportDate } from '../api/reportDates'
import { pollReportUpdates, type ReportReadMode } from '../api/reportRequests'
import { getWeldingReport } from '../api/welding'
import { toError } from '../utils/errors'
import { weldingProcessOption, weldingProductionTrendOption, type WeldingProductionMetric } from '../utils/weldingChartOptions'
import { weldingDisplay, weldingProcessRows } from '../utils/weldingReport'
import ReportDataStatus from './ReportDataStatus.vue'
import ReportFeedback from './ReportFeedback.vue'
import ReportPanelState from './ReportPanelState.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import WeldingChart from './WeldingChart.vue'

const { report, today, lineId, projectNo, deviceNo, refresh, active } = defineProps<{
  report: Pick<WeldingReport<'jobs'>, 'summary' | 'daily' | 'project_output'> | null
  appliedLabel: string
  today: string; lineId: string; projectNo: string; deviceNo: string; refresh: number; active: boolean
}>()
const vars = useThemeVars()
const id = useId()
const metric = shallowRef<WeldingProductionMetric>('weld_length_m')
const chartLabel = computed(() => metric.value === 'weld_length_m' ? '每日焊接长度' : '每日焊接件数')
const metricTheme = {
  buttonBorderColor: 'transparent', buttonBorderColorActive: 'transparent',
  buttonColor: 'transparent', buttonColorActive: 'rgb(var(--primary-color) / .12)',
}
const countColor = computed(() => vars.value.primaryColor === vars.value.successColor ? vars.value.textColor2 : vars.value.successColor)
const weekDates = computed(() => Array.from({ length: 7 }, (_, index) => offsetReportDate(today, index - 6)))
const week = shallowRef<WeldingReport<'jobs'>>()
const weekLoading = shallowRef(false)
const weekError = shallowRef('')
const trendSummary = computed(() => week.value?.summary)
const trendRows = computed(() => {
  if (!week.value) return []
  const days = new Map(week.value.daily.map(row => [row.production_date, row]))
  return weekDates.value.map(production_date => days.get(production_date) ?? { production_date, weld_length_m: 0, involved_part_count: 0 })
})
const trend = computed(() => weldingProductionTrendOption(trendRows.value, vars.value, metric.value))
const retryWeek = shallowRef<() => void>()

watch([weekDates, () => lineId, () => projectNo, () => deviceNo, () => refresh, () => active],
  ([dates, line, project_no, device_no, revision, enabled], previous, onCleanup) => {
    if (!enabled) return
    if (dates !== previous[0] || line !== previous[1] || project_no !== previous[2] || device_no !== previous[3]) {
      week.value = undefined
    }
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    const signal = controller.signal
    const query = { start: dates[0], end: today, project_no, device_no }
    const get = (mode: ReportReadMode) => getWeldingReport('dashboard', query, signal, false, { lineId: line, mode })
    async function load(mode: ReportReadMode) {
      weekLoading.value = true
      weekError.value = ''
      try {
        const initial = await get(mode)
        if (signal.aborted) return
        week.value = initial
        await pollReportUpdates(initial, () => get('poll'), value => { week.value = value }, signal)
      } catch (caught) {
        if (!signal.aborted) weekError.value = toError(caught).message
      } finally {
        if (!signal.aborted) weekLoading.value = false
      }
    }
    retryWeek.value = () => load('refresh').catch(reportAsyncError)
    load(previous[4] !== undefined && revision !== previous[4] ? 'refresh' : week.value ? 'poll' : 'read').catch(reportAsyncError)
  }, { immediate: true })
const projectLimit = 6
const projectOutput = computed(() => (report?.project_output ?? []).slice(0, projectLimit).map(row => ({
  ...row,
  label: row.project_no
    ? row.project_name && row.project_name !== row.project_no ? `${row.project_name} · ${row.project_no}` : row.project_no
    : row.project_status === 'ambiguous' ? '归属待核实' : '未归属项目',
})))
const maxProjectLength = computed(() => projectOutput.value[0]?.weld_length_m || 1)
const processes = computed(() => {
  const { primaryColor, errorColor, warningColor, textColor3 } = vars.value
  const palette = [primaryColor, countColor.value, warningColor, errorColor, textColor3]
  return (report ? weldingProcessRows(report.summary) : []).flatMap((row, index) => row.length !== null && row.length > 0
    ? [{ ...row, length: row.length, color: palette[index] }] : [])
})
const processTotal = computed(() => processes.value.reduce((total, row) => total + row.length, 0))
const processChart = computed(() => weldingProcessOption(processes.value, processes.value.map(row => row.color)))
const formatLength = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format
const formatShare = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 }).format
const processTotalLabel = computed(() => formatLength(processTotal.value))
</script>

<template>
  <div class="production-charts report-chart-pair">
    <ReportTrendPanel class="production-trend" title="每日焊接趋势" :subtitle="`最近 7 天 · ${weekDates[0]} 至 ${today}`" :chart-label="chartLabel"
      :has-data="trendRows.length > 0" :loading="weekLoading" :error="weekError" :show-table="false"
      loading-title="正在读取最近 7 天焊接数据" error-title="最近 7 天焊接趋势读取失败" @retry="retryWeek?.()">
      <template #actions>
        <NRadioGroup v-if="trendSummary" v-model:value="metric" :theme-overrides="metricTheme" class="metric-selector" size="small" aria-label="每日趋势指标">
          <NRadioButton value="weld_length_m"><span class="metric-choice">近七天焊接长度 <strong>{{ formatLength(trendSummary.weld_length_m) }} <small>m</small></strong></span></NRadioButton>
          <NRadioButton value="involved_part_count"><span class="metric-choice">近七天焊接件数 <strong>{{ trendSummary.involved_part_count }} <small>件</small></strong></span></NRadioButton>
        </NRadioGroup>
      </template>
      <template #chart><WeldingChart v-if="trendRows.length" :option="trend" :label="chartLabel" aria-hidden="true" /></template>
      <template #footer>
        <ReportDataStatus v-if="!weekError" status-only :meta="week?.meta" />
        <ReportFeedback v-if="weekError && trendRows.length" type="warning" title="最近 7 天趋势更新失败" :message="weekError" action-label="重试" @action="retryWeek?.()" />
      </template>
    </ReportTrendPanel>

    <section v-if="report?.daily.length" class="panel breakdown" :aria-labelledby="id + '-projects'">
      <header class="panel-title">
        <h2 :id="id + '-projects'">项目焊接产出</h2>
        <small>{{ appliedLabel }}</small>
        <small v-if="(report?.project_output?.length ?? 0) > projectLimit">按长度取前 {{ projectLimit }} 组</small>
      </header>
      <ul v-if="projectOutput.length" class="project-bars">
        <li v-for="row in projectOutput" :key="`${row.project_status}:${row.project_no ?? ''}`">
          <span class="project-label" :title="row.label">{{ row.label }}</span>
          <div class="bar-track" aria-hidden="true"><span :style="{ width: (row.weld_length_m / maxProjectLength * 100) + '%' }" /></div>
          <div class="project-values">
            <strong>{{ weldingDisplay(row.weld_length_m, 'weld_length_m') }} <small>m</small></strong>
            <small>{{ weldingDisplay(row.welding_time, 'welding_time') }} h · {{ weldingDisplay(row.involved_part_count, 'involved_part_count') }} 件</small>
          </div>
        </li>
      </ul>
      <ReportPanelState v-else title="暂无项目产出数据" />
    </section>

    <section v-if="report?.daily.length" class="panel breakdown" :aria-labelledby="id + '-processes'">
      <header class="panel-title"><h2 :id="id + '-processes'">焊接工艺长度占比</h2><small>{{ appliedLabel }}</small></header>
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
</template>

<style scoped>
.production-charts > .panel { min-width:0; margin:0; border:var(--border-width) solid var(--theme-border-color); border-radius:var(--report-panel-radius); overflow:hidden; }
.production-trend { grid-column:1 / -1; }
.metric-selector { padding:var(--space-half); border-radius:var(--theme-border-radius); background:rgb(var(--primary-color) / .04); }
.metric-choice { display:inline-flex; align-items:baseline; gap:var(--space-2); font-size:var(--font-auxiliary); font-weight:500; }
.metric-choice strong,.project-bars strong,.process-list strong,.process-total strong { color:var(--text-color-1); font-variant-numeric:tabular-nums; font-weight:650; white-space:nowrap; }
.production-charts small { color:var(--text-color-3); font-size:var(--font-auxiliary); font-weight:400; }
.breakdown { display:flex; flex-direction:column; }
.breakdown > .panel-title { min-height:var(--panel-heading-height); flex-wrap:wrap; gap:var(--space-2); padding:var(--space-2) var(--space-4); }
.project-bars,.process-list { display:grid; align-content:center; gap:var(--space-2); margin:0; list-style:none; }
.project-bars { flex:1; padding:var(--space-4); }
.project-bars li { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1.5fr) minmax(92px,max-content); align-items:center; gap:var(--space-3); font-variant-numeric:tabular-nums; }
.project-label { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.project-values { display:grid; justify-items:end; gap:var(--space-half); white-space:nowrap; }
.process-list strong,.process-list li > span:last-child { text-align:right; }
.bar-track { height:8px; border-radius:var(--radius-small); background:rgb(var(--primary-color) / .09); overflow:hidden; }
.bar-track > span { display:block; height:100%; border-radius:inherit; background:rgb(var(--primary-color)); }
.process-breakdown { --process-donut-size:144px; flex:1; display:grid; grid-template-columns:var(--process-donut-size) minmax(0,max-content); align-items:center; justify-content:center; gap:var(--space-6); padding:var(--space-4); min-height:170px; }
.process-donut { position:relative; height:var(--process-donut-size); }
.process-donut :deep(.welding-chart) { min-height:0; }
.process-total { position:absolute; inset:0; display:grid; align-content:center; grid-template-columns:minmax(0,1fr); width:96px; margin-inline:auto; gap:var(--space-1); text-align:center; pointer-events:none; }
.process-total > span,.process-list li > span:last-child { color:var(--text-color-3); font-size:var(--font-auxiliary); font-variant-numeric:tabular-nums; }
.process-total strong { font-size:var(--font-section-title); overflow:hidden; text-overflow:ellipsis; pointer-events:auto; }
.process-list { grid-template-columns:max-content max-content max-content; column-gap:var(--space-3); padding:0; }
.process-list li { display:grid; grid-column:1/-1; grid-template-columns:subgrid; align-items:center; min-height:20px; }
.process-list li > span:first-child { min-width:0; white-space:nowrap; }
.process-list i { display:inline-block; width:var(--legend-dot-size); height:var(--legend-dot-size); margin-inline-end:var(--space-2); border-radius:50%; }
</style>
