<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Empty } from '@/components/ui/empty'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Button } from '@/components/ui/button'
import { ArrowDownLeft, ArrowUpRight, Layers, Activity, ChartNoAxesCombined } from '@lucide/vue'
import { Card } from '@/components/ui/card'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { useResizeObserver } from '@vueuse/core'
import { hashKey, useQuery } from '@tanstack/vue-query'
import { reportAsyncError } from '../api/browserObservations'
import { queryClient } from '../api/queryClient'

import type { EChartsType as ECharts } from 'echarts/core'
import type { EChartsOption } from 'echarts'
import type { UsageReport } from '../types/usage'

import { computed, watch, onBeforeUnmount, shallowRef, reactive, ref } from 'vue'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { getLlmUsageReport } from '../api/system.ts'
import { offsetReportDate, recentTwelveMonthStart, reportToday } from '../api/reportDates.ts'
import { formatChineseDate, formatChineseMonth } from '../utils/dateDisplay.ts'
import { useReportChartTheme } from '../composables/useReportChartTheme.ts'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import ModelConfiguration from '@/components/settings/ModelConfiguration.vue'

use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const today = reportToday()
const draft = reactive({ startDate: `${today.slice(0, 7)}-01`, endDate: today, scene: '', granularity: 'day' })
const applied = ref({ ...draft })
const filtersDirty = computed(() => draft.startDate !== applied.value.startDate || draft.endDate !== applied.value.endDate
  || draft.scene !== applied.value.scene || draft.granularity !== applied.value.granularity)
const report = shallowRef<UsageReport>()
const validation = ref('')
const { data, isFetching: loading, error: failure, refetch } = useQuery({
  queryKey: ['model-usage', applied],
  queryFn: ({ signal }) => getLlmUsageReport(applied.value, { signal }),
}, queryClient)
const error = computed(() => validation.value || failure.value?.message)
watch(data, value => { if (value) report.value = value }, { immediate: true })
watch(report, drawChart, { flush: 'post' })
const chartElement = ref<HTMLElement | null>(null)
const scenes: Record<string, string> = { leadership: '领导报表', workshop: '车间报表', equipment: '设备报表', alarm: '告警分析', custom: '自定义报表', welding: '焊接分析', profile_cutting: '型材切割分析', other: '其他调用' }
const formatter = new Intl.NumberFormat('zh-CN')
const summary = computed(() => report.value?.summary)
const series = computed(() => (report.value?.series || []).filter(row => row.call_count !== null && row.call_count > 0))
const periods = computed(() => [...series.value].reverse())
const missingCount = computed(() => summary.value ? summary.value.call_count - summary.value.metered_count : 0)
let chart: ECharts | null = null
useResizeObserver(chartElement, () => chart?.resize())
const chartTheme = useReportChartTheme(() => { disposeChart(); drawChart() })

function disposeChart() {
  chart?.dispose()
  chart = null
}

function number(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : formatter.format(value)
}

function seconds(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : `${(value / 1000).toFixed(2)} 秒`
}

function sceneName(value: string) {
  return scenes[value] || '其他调用'
}

const previousEnd = offsetReportDate(draft.startDate, -1)
const presets = [
  { label: '本月', start: draft.startDate, end: today },
  { label: '上月', start: `${previousEnd.slice(0, 7)}-01`, end: previousEnd },
  { label: '今年', start: `${today.slice(0, 4)}-01-01`, end: today },
  { label: '近 12 个月', start: recentTwelveMonthStart(today), end: today, monthly: true },
]
const activePreset = computed(() => presets.find(range => draft.startDate === range.start && draft.endDate === range.end)?.label ?? '')
function preset(range: typeof presets[number]) {
  draft.startDate = range.start
  draft.endDate = range.end
  if (range.monthly) draft.granularity = 'month'
  validation.value = ''
}

function drawChart() {
  if (!series.value.length) { disposeChart(); return }
  if (!chartElement.value || !report.value) return
  chart ??= init(chartElement.value, chartTheme.darkMode.value ? 'dark' : undefined)
  const rows = series.value
  chart.setOption<EChartsOption>({
    animation: false,
    backgroundColor: 'transparent',
    color: [chartTheme.vars.value.infoColor, chartTheme.vars.value.lengthColor, chartTheme.vars.value.durationColor],
    textStyle: { fontFamily: chartTheme.vars.value.fontFamily, color: chartTheme.vars.value.textColor2 },
    tooltip: { trigger: 'axis', renderMode: 'richText', confine: true, backgroundColor: chartTheme.vars.value.popoverColor, borderColor: chartTheme.vars.value.borderColor, textStyle: { color: chartTheme.vars.value.textColor1 } },
    legend: { top: 8, data: ['总 token', '输入 token', '输出 token'] },
    grid: { left: 16, right: 16, top: 48, bottom: 16, containLabel: true },
    xAxis: { type: 'category', data: rows.map((row) => report.value?.granularity === 'day' ? row.period.slice(5) : row.period), axisTick: { show: false } },
    yAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: chartTheme.vars.value.dividerColor } } },
    series: [
      { name: '总 token', type: 'line', data: rows.map((row) => row.total_tokens), connectNulls: false, symbolSize: 5 },
      { name: '输入 token', type: 'bar', data: rows.map((row) => row.input_tokens), barMaxWidth: 16 },
      { name: '输出 token', type: 'bar', data: rows.map((row) => row.output_tokens), barMaxWidth: 16 },
    ],
  }, true)
}

function load(values = applied.value) {
  validation.value = ''
  if (hashKey([values]) === hashKey([applied.value])) refetch().catch(reportAsyncError)
  else applied.value = values
}

function query() {
  if (!draft.startDate || !draft.endDate || draft.endDate < draft.startDate) {
    validation.value = '请选择有效的开始和结束日期'
    return
  }
  if ((Date.parse(draft.endDate) - Date.parse(draft.startDate)) / 86400000 >= 366) {
    validation.value = '统计区间最长 366 天'
    return
  }
  load({ ...draft })
}

function changeGranularity(value: string) {
  draft.granularity = value
  load({ ...applied.value, granularity: value })
}

onBeforeUnmount(disposeChart)
const periodTableColumns = [
  { key: 'c0', title: '统计周期', width: 152, align: 'left', fixed: 'left' },
  { key: 'c1', title: '请求次数', width: 104, align: 'right' },
  { key: 'c2', title: '输入 token', width: 128, align: 'right' },
  { key: 'c3', title: '输出 token', width: 128, align: 'right' },
  { key: 'c4', title: '总 token', width: 128, align: 'right' },
  { key: 'c5', title: '用量已返回 / 请求', width: 176, align: 'right' },
  { key: 'c6', title: '请求失败', width: 104, align: 'right' },
] as const
const breakdownTableColumns = [
  { key: 'c0', title: '业务场景', width: 120, align: 'left', fixed: 'left' },
  { key: 'c1', title: '模型', minWidth: 200, align: 'left' },
  { key: 'c2', title: '请求次数', width: 104, align: 'right' },
  { key: 'c3', title: '输入 token', width: 128, align: 'right' },
  { key: 'c4', title: '输出 token', width: 128, align: 'right' },
  { key: 'c5', title: '总 token', width: 128, align: 'right' },
  { key: 'c6', title: '未返回总用量', width: 128, align: 'right' },
] as const
</script>

<template>
  <div class="model-usage-page management-page" :aria-busy="loading">
    <ManagementPageHero title="模型用量" :icon="ChartNoAxesCombined" />

    <ModelConfiguration />

    <Card class="gap-3 p-4" aria-label="用量查询条件">
      <form class="usage-filters" @submit.prevent="query">
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">开始日期</FieldLabel>
          <AppDatePicker :id="controlId" v-model="draft.startDate" aria-label="开始日期" required />
        </Field>
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">结束日期</FieldLabel>
          <AppDatePicker :id="controlId" v-model="draft.endDate" aria-label="结束日期" required />
        </Field>
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">业务场景</FieldLabel>
          <AppSelect :id="controlId" v-model="draft.scene" aria-label="业务场景"><option value="">全部场景</option><option v-for="(label, value) in scenes" :key="value" :value="value">{{ label }}</option></AppSelect>
        </Field>
        <Button type="submit" :loading="loading" :disabled="loading">{{ filtersDirty ? '应用筛选' : '查询用量' }}</Button>
      </form>
      <div class="usage-presets">
        <ToggleGroup type="single" :model-value="activePreset" :spacing="1" class="flex-wrap" aria-label="快捷区间">
          <ToggleGroupItem v-for="range in presets" :key="range.label" :value="range.label" class="h-6 px-2 text-xs"
            @click="preset(range)">{{ range.label }}</ToggleGroupItem>
        </ToggleGroup>
        <span v-if="filtersDirty && report" class="ml-auto text-xs text-amber-700 dark:text-amber-300" role="status">筛选尚未应用</span>
      </div>
    </Card>

    <FeedbackAlert v-if="error" severity="error" class="usage-message error" role="alert">{{ error }}<span v-if="report">，以下保留上次成功查询的数据。</span><Button variant="outline" :disabled="loading" @click="load()">重试</Button></FeedbackAlert>
    <p v-if="loading" class="usage-message" role="status">{{ report ? '正在更新用量，暂保留已显示的数据…' : '正在读取模型用量…' }}</p>

    <template v-if="report && summary">
      <div class="usage-range"><strong>{{ formatChineseDate(report.start_date) }} 至 {{ formatChineseDate(report.end_date) }}</strong><span>{{ report.scene ? sceneName(report.scene) : '全部场景' }} · {{ report.timezone }}</span>
        <details class="usage-method"><summary class="cursor-pointer text-xs text-muted-foreground hover:text-foreground">统计口径</summary><p>按请求开始时间归属日期，使用供应商实际返回的用量。缓存命中不新增调用，缺失用量不估算。</p></details>
      </div>
      <section class="report-kpi-grid usage-kpis" aria-label="区间用量概览">
        <article class="report-kpi-card">
          <span class="report-kpi-card__icon"><Layers aria-hidden="true" /></span>
          <span class="report-kpi-card__label">已记录总 token</span>
          <p><strong>{{ number(summary.total_tokens) }}</strong></p>
          <small>{{ number(summary.metered_count) }} / {{ number(summary.call_count) }} 次请求返回总用量</small>
        </article>
        <article class="report-kpi-card kpi-teal">
          <span class="report-kpi-card__icon"><ArrowDownLeft aria-hidden="true" /></span>
          <span class="report-kpi-card__label">输入 token</span>
          <p><strong>{{ number(summary.input_tokens) }}</strong></p>
          <small>{{ number(summary.input_metered_count) }} 次返回输入分项</small>
        </article>
        <article class="report-kpi-card kpi-duration">
          <span class="report-kpi-card__icon"><ArrowUpRight aria-hidden="true" /></span>
          <span class="report-kpi-card__label">输出 token</span>
          <p><strong>{{ number(summary.output_tokens) }}</strong></p>
          <small>{{ number(summary.output_metered_count) }} 次返回输出分项</small>
        </article>
        <article class="report-kpi-card kpi-amber">
          <span class="report-kpi-card__icon"><Activity aria-hidden="true" /></span>
          <span class="report-kpi-card__label">实际请求次数</span>
          <p><strong>{{ number(summary.call_count) }}</strong></p>
          <small>{{ number(summary.failed_count) }} 次请求失败 · 平均耗时 {{ seconds(summary.average_duration_ms) }}</small>
        </article>
      </section>
      <FeedbackAlert v-if="missingCount" severity="warning" class="usage-message warning" role="status">{{ number(missingCount) }} 次请求未返回总 token，用量合计可能不完整；“—”表示未返回，不代表零。</FeedbackAlert>

      <Card class="gap-3 p-4" aria-label="用量趋势与周期汇总">
        <header class="usage-panel-title"><h2>消耗趋势与周期汇总</h2>
          <ToggleGroup type="single" :model-value="report.granularity" :disabled="loading" :spacing="0.5" class="usage-tabs" aria-label="统计粒度">
            <ToggleGroupItem value="day" class="h-6 px-2 text-xs" @click="changeGranularity('day')">每日</ToggleGroupItem>
            <ToggleGroupItem value="month" class="h-6 px-2 text-xs" @click="changeGranularity('month')">每月</ToggleGroupItem>
          </ToggleGroup>
        </header>
        <div v-show="series.length" ref="chartElement" class="usage-chart" role="img" aria-label="总 token、输入 token 和输出 token 趋势，完整数值见下方周期汇总表"></div>
        <Empty v-if="!series.length" class="usage-empty" role="status">当前区间暂无用量记录。</Empty>
        <div v-if="series.length" class="history-wrap usage-periods">
          <AppReportTable :columns="periodTableColumns" :items="periods" :row-key="row => row.period" :paginate="false" :max-height="330" :loading="loading" aria-label="每日或每月 token 汇总">
            <template #c0="{ row }">{{ report.granularity === 'day' ? formatChineseDate(row.period) : formatChineseMonth(row.period) }}</template>
            <template #c1="{ row }">{{ number(row.call_count) }}</template>
            <template #c2="{ row }">{{ number(row.input_tokens) }}</template>
            <template #c3="{ row }">{{ number(row.output_tokens) }}</template>
            <template #c4="{ row }"><strong>{{ number(row.total_tokens) }}</strong></template>
            <template #c5="{ row }">{{ number(row.metered_count) }} / {{ number(row.call_count) }}</template>
            <template #c6="{ row }">{{ number(row.failed_count) }}</template>
          </AppReportTable>
        </div>
      </Card>

      <Card class="gap-3 p-4" aria-label="业务场景与模型消耗">
        <header class="usage-panel-title"><div><h2>场景与模型分布</h2></div></header>
        <div class="history-wrap">
          <AppReportTable :columns="breakdownTableColumns" :items="report.breakdown" :row-key="row => JSON.stringify([row.scene, row.model])" :paginate="false" :loading="loading" aria-label="业务场景与模型用量明细">
            <template #c0="{ row }">{{ sceneName(row.scene) }}</template>
            <template #c1="{ row }">{{ row.model || '未记录' }}</template>
            <template #c2="{ row }">{{ number(row.call_count) }}</template>
            <template #c3="{ row }">{{ number(row.input_tokens) }}</template>
            <template #c4="{ row }">{{ number(row.output_tokens) }}</template>
            <template #c5="{ row }"><strong>{{ number(row.total_tokens) }}</strong></template>
            <template #c6="{ row }">{{ number(row.call_count - row.metered_count) }}</template>
            <template #empty>暂无场景用量</template>
          </AppReportTable>
        </div>
      </Card>

    </template>
  </div>
</template>

<style scoped>
.model-usage-page{display:grid;gap:var(--space-4);min-width:0}.usage-filters{display:grid;grid-template-columns:repeat(3,minmax(0,1fr)) auto;align-items:end;gap:var(--space-4)}.usage-filters [data-slot="field"]{display:block;min-width:0}.usage-filters [data-slot="field-label"]{display:block;margin-bottom:var(--form-label-gap);color:var(--text-color-3);font-size:var(--font-auxiliary)}.usage-presets{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-1);font-size:var(--font-auxiliary);color:var(--text-color-3)}.usage-range{display:flex;align-items:center;flex-wrap:wrap;gap:var(--space-2) var(--space-5);font-size:var(--font-body)}.usage-range span,.usage-kpis small{color:var(--text-color-3);font-size:var(--font-auxiliary);line-height:1.7}.usage-kpis small{grid-column:1/-1}.usage-kpis .report-kpi-card{row-gap:var(--space-1)}.usage-kpis :deep(strong){overflow-wrap:anywhere;font-variant-numeric:tabular-nums}.usage-message{margin:0}.usage-message [data-slot="button"]{margin-left:var(--space-3)}.usage-tabs{display:flex;gap:var(--space-half);padding:var(--space-half);background:var(--muted);border-radius:var(--radius-lg)}.usage-tabs :deep([data-state="on"]){background:var(--card);box-shadow:var(--shadow-xs)}.usage-chart{height:240px}.usage-empty{padding:var(--space-5);text-align:center;color:var(--text-color-3)}.usage-panel-title{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:var(--space-3)}.usage-panel-title h2{margin:0;font-size:var(--font-section-title);font-weight:600}
@media(max-width:1100px){.usage-kpis,.usage-filters{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:560px){.usage-filters{grid-template-columns:1fr}.usage-kpis{gap:var(--space-3)}.usage-chart{height:var(--chart-height)}.usage-range{align-items:flex-start;flex-direction:column}.usage-kpis :deep([data-slot="card-content"]){padding:var(--space-3)}}
</style>
