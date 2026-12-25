<script setup lang="ts">
import StatusBadge from '@/components/common/StatusBadge.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import AppPagination from '@/components/common/AppPagination.vue'
import PageSizeSelect from '@/components/common/PageSizeSelect.vue'
import { trendGradient, productionTrendTheme } from '@/utils/reportChartTheme'
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { hashKey, useQuery } from '@tanstack/vue-query'
import { useResizeObserver } from '@vueuse/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { init, use, type EChartsType as ECharts } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsOption } from 'echarts'
import { Info } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Empty } from '@/components/ui/empty'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import { session } from '@/state/session'
import ModelConfiguration, { type ModelConfigSummary } from '@/components/settings/ModelConfiguration.vue'
import { getLlmUsageReport } from '@/api/system.ts'
import { reportAsyncError } from '@/api/browserObservations'
import { queryClient } from '@/api/queryClient'
import { offsetReportDate, recentTwelveMonthStart, reportToday } from '@/api/reportDates.ts'
import { formatChineseDate, formatChineseMonth } from '@/utils/dateDisplay.ts'
import { useReportChartTheme } from '@/composables/useReportChartTheme.ts'
import type { UsageReport } from '@/types/usage'

use([BarChart, LineChart, GridComponent, TooltipComponent, CanvasRenderer])

type TabKey = 'usage' | 'config'
type BreakdownSortKey = 'calls' | 'total'
type PeriodSortKey = 'period' | 'calls' | 'total'

const activeTab = ref<TabKey>('usage')
watch(() => session.user?.role, role => {
  if (role !== 'admin') activeTab.value = 'usage'
})
const configState = reactive<ModelConfigSummary>({
  ready: false,
  loading: true,
  activeEnabled: false,
  activeModel: '',
  restartRequired: false,
  dirty: false,
})

function onConfigState(next: ModelConfigSummary) {
  Object.assign(configState, next)
}

const today = reportToday()
const draft = reactive({ startDate: `${today.slice(0, 7)}-01`, endDate: today, scene: '', granularity: 'day' })
const applied = ref({ ...draft })
const filtersDirty = computed(() =>
  draft.startDate !== applied.value.startDate
  || draft.endDate !== applied.value.endDate
  || draft.scene !== applied.value.scene
  || draft.granularity !== applied.value.granularity,
)
const report = shallowRef<UsageReport>()
const validation = ref('')
const { data, isFetching: loading, error: failure, refetch } = useQuery({
  queryKey: ['model-usage', applied],
  queryFn: ({ signal }) => getLlmUsageReport(applied.value, { signal }),
}, queryClient)
const error = computed(() => validation.value || failure.value?.message)
watch(data, value => { if (value) report.value = value }, { immediate: true })
watch(report, () => {
  periodPage.value = 1
  drawChart()
}, { flush: 'post' })

const scenes: Record<string, string> = {
  leadership: '领导报表',
  workshop: '车间报表',
  equipment: '设备报表',
  alarm: '告警分析',
  custom: '自定义报表',
  welding: '焊接分析',
  profile_cutting: '型材切割分析',
  other: '其他调用',
}
const sceneDots: Record<string, string> = {
  leadership: 'is-in',
  workshop: 'is-in',
  equipment: 'is-in',
  alarm: 'is-warn',
  welding: 'is-out',
  profile_cutting: 'is-out',
}
const formatter = new Intl.NumberFormat('zh-CN')
const summary = computed(() => report.value?.summary)
const series = computed(() => (report.value?.series || []).filter(row => row.call_count !== null && row.call_count > 0))
const missingCount = computed(() => (summary.value ? summary.value.call_count - summary.value.metered_count : 0))

const inputShare = computed(() => {
  const s = summary.value
  if (!s || s.input_tokens === null || s.output_tokens === null) return null
  const sum = s.input_tokens + s.output_tokens
  if (sum <= 0) return null
  return {
    input: ((s.input_tokens / sum) * 100).toFixed(1),
    output: ((s.output_tokens / sum) * 100).toFixed(1),
  }
})

// 排序与分页状态
const breakdownSort = reactive<{ key: BreakdownSortKey; dir: 1 | -1 }>({ key: 'total', dir: -1 })
const periodSort = reactive<{ key: PeriodSortKey; dir: 1 | -1 }>({ key: 'period', dir: -1 })
const periodPage = ref(1)
const periodPageSize = ref(10)

const sortedBreakdown = computed(() => {
  const rows = [...(report.value?.breakdown || [])]
  rows.sort((a, b) => {
    const av = breakdownSort.key === 'calls' ? a.call_count : (a.total_tokens ?? -1)
    const bv = breakdownSort.key === 'calls' ? b.call_count : (b.total_tokens ?? -1)
    return (av - bv) * breakdownSort.dir
  })
  return rows
})
const maxBreakdownTotal = computed(() => Math.max(...sortedBreakdown.value.map(r => r.total_tokens ?? 0), 1))

const sortedPeriods = computed(() => {
  const rows = [...series.value]
  rows.sort((a, b) => {
    if (periodSort.key === 'period') return a.period.localeCompare(b.period) * periodSort.dir
    const av = periodSort.key === 'calls' ? (a.call_count ?? -1) : (a.total_tokens ?? -1)
    const bv = periodSort.key === 'calls' ? (b.call_count ?? -1) : (b.total_tokens ?? -1)
    return (av - bv) * periodSort.dir
  })
  return rows
})
const maxPeriodTotal = computed(() => Math.max(...sortedPeriods.value.map(r => r.total_tokens ?? 0), 1))
const totalPeriodPages = computed(() => Math.max(1, Math.ceil(sortedPeriods.value.length / periodPageSize.value)))
const pagedPeriods = computed(() => {
  const safePage = Math.min(periodPage.value, totalPeriodPages.value)
  const start = (safePage - 1) * periodPageSize.value
  return sortedPeriods.value.slice(start, start + periodPageSize.value)
})
const pageRangeLabel = computed(() => {
  const total = sortedPeriods.value.length
  if (!total) return '共 0 条'
  const safePage = Math.min(periodPage.value, totalPeriodPages.value)
  const start = (safePage - 1) * periodPageSize.value + 1
  const end = Math.min(safePage * periodPageSize.value, total)
  return `第 ${start}–${end} 条，共 ${total} 条`
})

function toggleBreakdownSort(key: BreakdownSortKey) {
  if (breakdownSort.key === key) breakdownSort.dir = breakdownSort.dir === -1 ? 1 : -1
  else {
    breakdownSort.key = key
    breakdownSort.dir = -1
  }
}

function togglePeriodSort(key: PeriodSortKey) {
  if (periodSort.key === key) periodSort.dir = periodSort.dir === -1 ? 1 : -1
  else {
    periodSort.key = key
    periodSort.dir = -1
  }
  periodPage.value = 1
}

function changePageSize(value: number) {
  periodPageSize.value = value
  periodPage.value = 1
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

const weekNames = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
function shortDate(value: string) {
  const [, month, day] = value.split('-')
  return `${Number(month)}月${Number(day)}日`
}
function weekday(value: string) {
  const parsed = Date.parse(`${value}T00:00:00`)
  return Number.isNaN(parsed) ? '' : weekNames[new Date(parsed).getDay()]
}

function percentLabel(part: number | null | undefined) {
  const total = summary.value?.total_tokens
  if (part === null || part === undefined || !total || total <= 0) return ''
  return `${((part / total) * 100).toFixed(1)}%`
}

function stackWidths(input: number | null, output: number | null, total: number | null, maxTotal: number) {
  if (total === null || total <= 0 || maxTotal <= 0) return null
  const outer = Math.max(4, Math.round((total / maxTotal) * 100))
  const inW = input !== null ? (input / total) * outer : 0
  const outW = output !== null ? (output / total) * outer : 0
  return { inW: `${inW.toFixed(1)}%`, outW: `${outW.toFixed(1)}%` }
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

const chartElement = ref<HTMLElement | null>(null)
let chart: ECharts | null = null
useResizeObserver(chartElement, () => chart?.resize())
const chartTheme = useReportChartTheme(() => {
  disposeChart()
  drawChart()
})

function disposeChart() {
  chart?.dispose()
  chart = null
}

function formatAxisTick(value: number) {
  if (value === 0) return '0'
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`
  if (value >= 1_000) return `${Math.round(value / 1_000)}k`
  return String(value)
}

function drawChart() {
  if (activeTab.value !== 'usage') return
  if (!series.value.length) {
    disposeChart()
    return
  }
  if (!chartElement.value || !report.value) return
  const dark = chartTheme.darkMode.value
  chart ??= init(chartElement.value, dark ? 'dark' : undefined)
  const rows = series.value

  const { tealText: lineColor, teal, sky, cardColor: cardBg } = chartTheme.vars.value
  const { axisLabel, gridColor, tooltip } = productionTrendTheme(chartTheme.vars.value)

  chart.setOption<EChartsOption>({
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: chartTheme.vars.value.fontFamily, color: axisLabel.color },
    tooltip: { ...tooltip, renderMode: 'richText' },
    grid: { left: 10, right: 14, top: 18, bottom: 8, containLabel: true },
    xAxis: {
      type: 'category',
      data: rows.map(row => (report.value?.granularity === 'day' ? row.period.slice(5) : row.period)),
      axisLine: { lineStyle: { color: gridColor } },
      axisTick: { show: false },
      axisLabel: { ...axisLabel, margin: 10 },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { ...axisLabel, formatter: formatAxisTick },
      splitLine: { lineStyle: { color: gridColor } },
    },
    series: [
      {
        name: '输入 token',
        type: 'bar',
        stack: 'io',
        barMaxWidth: 20,
        itemStyle: {
          color: trendGradient(teal),
          borderRadius: 3.5,
          borderColor: cardBg,
          borderWidth: 1.5,
        },
        data: rows.map(row => row.input_tokens),
      },
      {
        name: '输出 token',
        type: 'bar',
        stack: 'io',
        barMaxWidth: 20,
        itemStyle: {
          color: trendGradient(sky),
          borderRadius: 3.5,
          borderColor: cardBg,
          borderWidth: 1.5,
        },
        data: rows.map(row => row.output_tokens),
      },
      {
        name: '总 token',
        type: 'line',
        smooth: 0.35,
        connectNulls: false,
        symbol: 'circle',
        symbolSize: 6,
        lineStyle: { color: lineColor, width: 2 },
        itemStyle: { color: cardBg, borderColor: lineColor, borderWidth: 1.75 },
        areaStyle: {
          color: trendGradient(teal, 'area'),
        },
        data: rows.map(row => row.total_tokens),
      },
    ],
  }, true)
}

watch(activeTab, tab => {
  if (tab === 'usage') {
    requestAnimationFrame(() => {
      if (chart) chart.resize()
      else drawChart()
    })
  }
})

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
  periodPage.value = 1
  load({ ...applied.value, granularity: value })
}

onBeforeUnmount(disposeChart)

const breakdownColumns = computed(() => [
  { key: 'c0', title: '业务场景', ...columnWidths.name },
  { key: 'c1', title: '模型', ...columnWidths.file },
  { key: 'c2', title: '请求', ...columnWidths.metric, align: 'right', sort: { direction: breakdownSort.key === 'calls' ? breakdownSort.dir : undefined, toggle: () => toggleBreakdownSort('calls') } },
  { key: 'c3', title: '输入', ...columnWidths.length, align: 'right' },
  { key: 'c4', title: '输出', ...columnWidths.length, align: 'right' },
  { key: 'c5', title: '总 token · 占比', min: 260, max: 360, grow: 2, align: 'right', sort: { direction: breakdownSort.key === 'total' ? breakdownSort.dir : undefined, toggle: () => toggleBreakdownSort('total') } },
  { key: 'c6', title: '未返回', ...columnWidths.metric, align: 'right' },
] as const)

const periodColumns = computed(() => [
  { key: 'c0', title: '统计周期', min: 152, max: 224, grow: 1, sort: { direction: periodSort.key === 'period' ? periodSort.dir : undefined, toggle: () => togglePeriodSort('period') } },
  { key: 'c1', title: '请求', ...columnWidths.metric, align: 'right', sort: { direction: periodSort.key === 'calls' ? periodSort.dir : undefined, toggle: () => togglePeriodSort('calls') } },
  { key: 'c2', title: '输入', ...columnWidths.length, align: 'right' },
  { key: 'c3', title: '输出', ...columnWidths.length, align: 'right' },
  { key: 'c4', title: '总 token', min: 212, max: 312, grow: 2, align: 'right', sort: { direction: periodSort.key === 'total' ? periodSort.dir : undefined, toggle: () => togglePeriodSort('total') } },
  { key: 'c5', title: '已返回 / 请求', min: 152, max: 208, grow: 1, align: 'right' },
  { key: 'c6', title: '失败', ...columnWidths.metric, align: 'right' },
] as const)
</script>

<template>
  <Tabs v-model="activeTab" activation-mode="manual" :unmount-on-hide="false" class="usage-page" :aria-busy="loading">
    <!-- 开放式页头 -->
    <header class="usage-head">
      <div class="usage-head__left">
        <h1>模型用量</h1>
        <Button variant="outline" size="xs"
          v-if="session.user?.role === 'admin' && configState.ready"
          data-slot="status-pill"
          type="button"
          class="rounded-full text-muted-foreground"
          title="前往模型配置"
          @click="activeTab = 'config'"
        >
          <span
            class="usage-status-dot"
            :class="{
              'is-off': !configState.activeEnabled,
              'is-warn': configState.restartRequired,
            }"
          />
          <span>{{ !configState.activeEnabled ? '未启用' : configState.restartRequired ? '待重启' : '已启用' }}</span>
          <code>{{ configState.activeModel || '未配置' }}</code>
        </Button>
      </div>

      <TabsList v-if="session.user?.role === 'admin'" aria-label="视图切换">
        <TabsTrigger value="usage" data-slot="tab-btn">
          用量统计
        </TabsTrigger>
        <TabsTrigger value="config" data-slot="tab-btn">
          <span>模型配置</span>
          <span v-if="configState.dirty || configState.restartRequired" class="usage-seg__dot" aria-hidden="true" />
        </TabsTrigger>
      </TabsList>
    </header>

    <!-- 待重启提醒（仅在统计视图提示，配置视图自身已展示） -->
    <div v-if="session.user?.role === 'admin' && activeTab === 'usage' && configState.restartRequired" class="usage-banner" role="status">
      <span>接口地址、密钥或启用状态已变更，需重启 Web 和 Worker 后生效。</span>
      <Button variant="link" size="xs" data-slot="banner-link" type="button" class="h-auto p-0 text-inherit underline" @click="activeTab = 'config'">查看配置</Button>
    </div>

    <!-- ==================== 视图一：用量统计 ==================== -->
    <TabsContent as="section" value="usage" class="usage-view">
      <!-- 开放式单行筛选栏 -->
      <form class="usage-toolbar" aria-label="用量查询条件" @submit.prevent="query">
        <ToggleGroup type="single" :model-value="activePreset" size="sm" :spacing="1" aria-label="快捷区间" class="flex-wrap">
          <ToggleGroupItem v-for="range in presets" :key="range.label" :value="range.label" data-slot="preset-btn"
            @click="preset(range)">{{ range.label }}</ToggleGroupItem>
        </ToggleGroup>

        <span class="usage-toolbar__sep" aria-hidden="true" />

        <div class="usage-date-pair">
          <AppDatePicker v-model="draft.startDate" class="usage-date-ctrl" aria-label="开始日期" required />
          <span class="usage-date-pair__sep">至</span>
          <AppDatePicker v-model="draft.endDate" class="usage-date-ctrl" aria-label="结束日期" required />
        </div>

        <AppSelect v-model="draft.scene" class="usage-scene-ctrl" aria-label="业务场景">
          <option value="">全部场景</option>
          <option v-for="(label, value) in scenes" :key="value" :value="value">{{ label }}</option>
        </AppSelect>

        <div class="usage-toolbar__right">
          <span v-if="filtersDirty && report" class="usage-dirty" role="status">筛选尚未应用</span>
          <Button type="submit" size="sm" class="usage-apply-btn" :loading="loading" :disabled="loading">
            {{ filtersDirty ? '应用筛选' : '查询用量' }}
          </Button>
        </div>
      </form>

      <FeedbackAlert v-if="error" severity="error" role="alert">
        {{ error }}<span v-if="report">，以下保留上次成功查询的数据。</span>
        <Button variant="outline" size="sm" class="ml-2" :disabled="loading" @click="load()">重试</Button>
      </FeedbackAlert>
      <p v-if="loading && !report" class="usage-loading" role="status">正在读取模型用量…</p>

      <template v-if="report && summary">
        <div class="usage-meta">
          <div class="usage-meta__left">
            <strong>{{ formatChineseDate(report.start_date) }} 至 {{ formatChineseDate(report.end_date) }}</strong>
            <span>·</span>
            <span>{{ report.scene ? sceneName(report.scene) : '全部场景' }}</span>
            <span>·</span>
            <span>{{ report.timezone }}</span>
          </div>
          <Popover>
            <PopoverTrigger as-child>
              <Button variant="ghost" size="sm" data-slot="method-trigger" type="button" class="gap-1 px-2 text-xs text-muted-foreground">
                <Info :size="13" aria-hidden="true" />
                <span>口径</span>
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" class="w-72 text-xs leading-relaxed">
              <strong class="mb-1 block font-semibold text-foreground">统计口径</strong>
              按请求开始时间归属日期，使用供应商实际返回的用量。缓存命中不新增调用，缺失用量不估算；“—”表示未返回，不代表零。
            </PopoverContent>
          </Popover>
        </div>

        <div v-if="missingCount" class="usage-banner" role="status">
          <span>{{ number(missingCount) }} 次请求未返回总 token，“—”表示未返回，不代表零。</span>
        </div>

        <!-- 3:1 Bento KPI 概览：Token 复合主卡 + 实际请求独立卡 -->
        <section class="usage-kpi-bento" aria-label="区间用量概览">
          <article class="usage-kpi-token">
            <div class="usage-kpi-token__top">
              <div class="usage-kpi-hero">
                <div class="usage-kpi__label">
                  <i class="usage-swatch is-total" aria-hidden="true" />
                  <span>已记录总 token</span>
                  <StatusBadge v-if="missingCount" severity="warning">缺 {{ number(missingCount) }}</StatusBadge>
                </div>
                <strong class="usage-kpi__hero-val" :class="{ 'is-muted': summary.total_tokens === null }">
                  {{ number(summary.total_tokens) }}
                </strong>
              </div>

              <div class="usage-kpi-sub">
                <div class="usage-kpi__label">
                  <i class="usage-swatch is-in" aria-hidden="true" />
                  <span>输入 token</span>
                  <span v-if="inputShare" class="usage-kpi-pct is-in">{{ inputShare.input }}%</span>
                </div>
                <strong class="usage-kpi__val" :class="{ 'is-muted': summary.input_tokens === null }">
                  {{ number(summary.input_tokens) }}
                </strong>
              </div>

              <div class="usage-kpi-sub">
                <div class="usage-kpi__label">
                  <i class="usage-swatch is-out" aria-hidden="true" />
                  <span>输出 token</span>
                  <span v-if="inputShare" class="usage-kpi-pct is-out">{{ inputShare.output }}%</span>
                </div>
                <strong class="usage-kpi__val" :class="{ 'is-muted': summary.output_tokens === null }">
                  {{ number(summary.output_tokens) }}
                </strong>
              </div>
            </div>

            <div v-if="inputShare" class="usage-ratio__track" aria-hidden="true">
              <i class="is-in" :style="{ width: `${inputShare.input}%` }" />
              <i class="is-out" :style="{ width: `${inputShare.output}%` }" />
            </div>
          </article>

          <article class="usage-kpi-req">
            <div class="usage-kpi-hero">
              <div class="usage-kpi__label">
                <span>实际请求</span>
              </div>
              <strong class="usage-kpi__hero-val">{{ number(summary.call_count) }}</strong>
            </div>
            <div v-if="summary.failed_count || summary.average_duration_ms !== null" class="usage-kpi-req__foot">
              <StatusBadge v-if="summary.failed_count" severity="error">{{ number(summary.failed_count) }} 失败</StatusBadge>
              <span v-if="summary.average_duration_ms !== null" class="usage-chip-dur">{{ seconds(summary.average_duration_ms) }}</span>
            </div>
          </article>
        </section>

        <!-- 趋势图卡片 -->
        <section class="usage-card" aria-label="消耗趋势">
          <header class="usage-card__head">
            <div class="usage-card__title">
              <h2>消耗趋势</h2>
              <div class="trend-legend" aria-hidden="true">
                <span><i class="total line" />总 token</span>
                <span><i class="teal" />输入</span>
                <span><i class="sky" />输出</span>
              </div>
            </div>
            <ToggleGroup type="single" :model-value="report.granularity" size="sm" :spacing="1" class="flex-wrap" aria-label="统计粒度">
              <ToggleGroupItem value="day" data-slot="gran-btn" :disabled="loading" @click="report.granularity !== 'day' && changeGranularity('day')">每日</ToggleGroupItem>
              <ToggleGroupItem value="month" data-slot="gran-btn" :disabled="loading" @click="report.granularity !== 'month' && changeGranularity('month')">每月</ToggleGroupItem>
            </ToggleGroup>
          </header>

          <div v-show="series.length" ref="chartElement" class="usage-chart" role="img" aria-label="总 token、输入 token 和输出 token 趋势" />
          <Empty v-if="!series.length" class="usage-empty" role="status">暂无用量记录</Empty>
        </section>

        <!-- 场景与模型分布（自适应百分比列宽） -->
        <section class="usage-card" aria-label="场景与模型分布">
          <header class="usage-card__head">
            <div class="usage-card__title">
              <h2>场景与模型分布</h2>
              <span class="usage-card__count">{{ report.breakdown.length }} 项</span>
            </div>
          </header>
          <AppReportTable table-id="usage-models" aria-label="场景与模型分布"
            :columns="breakdownColumns" :items="sortedBreakdown" :row-key="row => `${row.scene}::${row.model}`"
            :paginate="false" :max-height="null"
            :row-class-name="row => row.call_count - row.metered_count > 0 ? 'is-issue' : ''" :summary="!!sortedBreakdown.length"
          >

            <template #header-c3><span class="usage-th"><i class="th-dot is-in" />输入</span></template>
            <template #header-c4><span class="usage-th"><i class="th-dot is-out" />输出</span></template>

            <template #empty>暂无场景用量</template>
            <template #c0="{ row }">
              <span class="usage-scene">
                <i class="usage-scene-dot" :class="sceneDots[row.scene] || ''" aria-hidden="true" />
                <span class="truncate" :title="sceneName(row.scene)">{{ sceneName(row.scene) }}</span>
              </span>
            </template>
            <template #c1="{ row }"><span :title="row.model || '未记录'"><span class="usage-model-chip">{{ row.model || '未记录' }}</span></span></template>
            <template #c2="{ row }">{{ number(row.call_count) }}</template>
            <template #c3="{ row }"><span :class="{ 'is-missing': row.input_tokens === null }">{{ number(row.input_tokens) }}</span></template>
            <template #c4="{ row }"><span :class="{ 'is-missing': row.output_tokens === null }">{{ number(row.output_tokens) }}</span></template>
            <template #c5="{ row }">
              <span v-if="row.total_tokens !== null" class="usage-total-cell">
                <span class="usage-pct">{{ percentLabel(row.total_tokens) }}</span>
                <span
                  v-if="stackWidths(row.input_tokens, row.output_tokens, row.total_tokens, maxBreakdownTotal)"
                  class="usage-stack"
                  :title="`输入 ${number(row.input_tokens)} / 输出 ${number(row.output_tokens)}`"
                >
                  <i class="is-in" :style="{ width: stackWidths(row.input_tokens, row.output_tokens, row.total_tokens, maxBreakdownTotal)?.inW }" />
                  <i class="is-out" :style="{ width: stackWidths(row.input_tokens, row.output_tokens, row.total_tokens, maxBreakdownTotal)?.outW }" />
                </span>
                <strong class="usage-total-num">{{ number(row.total_tokens) }}</strong>
              </span>
              <span v-else class="is-missing">—</span>
            </template>
            <template #c6="{ row }">
              <span :class="{ 'is-zero': row.call_count - row.metered_count === 0 }">
                <StatusBadge v-if="row.call_count - row.metered_count > 0" severity="warning">
                  {{ number(row.call_count - row.metered_count) }}
                </StatusBadge>
                <template v-else>—</template>
              </span>
            </template>
            <template #summary-c0><span class="usage-foot-label">合计</span></template>
            <template #summary-c2>{{ number(summary.call_count) }}</template>
            <template #summary-c3><span :class="{ 'is-missing': summary.input_tokens === null }">{{ number(summary.input_tokens) }}</span></template>
            <template #summary-c4><span :class="{ 'is-missing': summary.output_tokens === null }">{{ number(summary.output_tokens) }}</span></template>
            <template #summary-c5>
              <span v-if="summary.total_tokens !== null" class="usage-total-cell">
                <span class="usage-pct">100%</span>
                <strong class="usage-total-num">{{ number(summary.total_tokens) }}</strong>
              </span>
              <span v-else class="is-missing">—</span>
            </template>
            <template #summary-c6>
              <span :class="{ 'is-zero': !missingCount }">
                <StatusBadge v-if="missingCount" severity="warning">{{ number(missingCount) }}</StatusBadge>
                <template v-else>—</template>
              </span>
            </template>
          </AppReportTable>
        </section>

        <!-- 周期汇总（自适应列宽 + 分页） -->
        <section v-if="series.length" class="usage-card" aria-label="周期汇总">
          <header class="usage-card__head">
            <div class="usage-card__title">
              <h2>周期汇总</h2>
              <span class="usage-card__count">{{ sortedPeriods.length }} {{ report.granularity === 'day' ? '天' : '个月' }}</span>
            </div>
          </header>
          <AppReportTable table-id="usage-periods" aria-label="周期汇总"
            :columns="periodColumns" :items="pagedPeriods" :row-key="row => row.period"
            :paginate="false" :page="periodPage" :page-size="periodPageSize" :total="sortedPeriods.length"
            :row-class-name="row => (row.metered_count !== null && row.call_count !== null && row.metered_count < row.call_count) || (row.failed_count !== null && row.failed_count > 0) ? 'is-issue' : ''" summary
          >

            <template #header-c2><span class="usage-th"><i class="th-dot is-in" />输入</span></template>
            <template #header-c3><span class="usage-th"><i class="th-dot is-out" />输出</span></template>

            <template #c0="{ row }">
              <span class="is-primary">
                <span v-if="report.granularity === 'day'" class="usage-date-cell" :title="formatChineseDate(row.period)">
                  <span>{{ shortDate(row.period) }}</span>
                  <span class="usage-wk">{{ weekday(row.period) }}</span>
                </span>
                <span v-else>{{ formatChineseMonth(row.period) }}</span>
              </span>
            </template>
            <template #c1="{ row }">{{ number(row.call_count) }}</template>
            <template #c2="{ row }"><span :class="{ 'is-missing': row.input_tokens === null }">{{ number(row.input_tokens) }}</span></template>
            <template #c3="{ row }"><span :class="{ 'is-missing': row.output_tokens === null }">{{ number(row.output_tokens) }}</span></template>
            <template #c4="{ row }">
              <span v-if="row.total_tokens !== null" class="usage-total-cell">
                <span
                  v-if="stackWidths(row.input_tokens, row.output_tokens, row.total_tokens, maxPeriodTotal)"
                  class="usage-stack"
                  :title="`输入 ${number(row.input_tokens)} / 输出 ${number(row.output_tokens)}`"
                >
                  <i class="is-in" :style="{ width: stackWidths(row.input_tokens, row.output_tokens, row.total_tokens, maxPeriodTotal)?.inW }" />
                  <i class="is-out" :style="{ width: stackWidths(row.input_tokens, row.output_tokens, row.total_tokens, maxPeriodTotal)?.outW }" />
                </span>
                <strong class="usage-total-num">{{ number(row.total_tokens) }}</strong>
              </span>
              <span v-else class="is-missing">—</span>
            </template>
            <template #c5="{ row }">
              <StatusBadge
                v-if="row.metered_count !== null && row.call_count !== null && row.metered_count < row.call_count"
                severity="warning"
              >
                {{ number(row.metered_count) }} / {{ number(row.call_count) }}
              </StatusBadge>
              <span v-else class="usage-ratio-ok">{{ number(row.metered_count) }} / {{ number(row.call_count) }}</span>
            </template>
            <template #c6="{ row }">
              <span :class="{ 'is-zero': !row.failed_count }">
                <StatusBadge v-if="row.failed_count && row.failed_count > 0" severity="error">{{ number(row.failed_count) }}</StatusBadge>
                <template v-else>—</template>
              </span>
            </template>
            <template #summary-c0><span class="usage-foot-label">区间合计</span></template>
            <template #summary-c1>{{ number(summary.call_count) }}</template>
            <template #summary-c2><span :class="{ 'is-missing': summary.input_tokens === null }">{{ number(summary.input_tokens) }}</span></template>
            <template #summary-c3><span :class="{ 'is-missing': summary.output_tokens === null }">{{ number(summary.output_tokens) }}</span></template>
            <template #summary-c4>
              <strong v-if="summary.total_tokens !== null" class="usage-total-num">{{ number(summary.total_tokens) }}</strong>
              <span v-else class="is-missing">—</span>
            </template>
            <template #summary-c5>
              <StatusBadge v-if="missingCount" severity="warning">{{ number(summary.metered_count) }} / {{ number(summary.call_count) }}</StatusBadge>
              <span v-else class="usage-ratio-ok">{{ number(summary.metered_count) }} / {{ number(summary.call_count) }}</span>
            </template>
            <template #summary-c6>
              <span :class="{ 'is-zero': !summary.failed_count }">
                <StatusBadge v-if="summary.failed_count > 0" severity="error">{{ number(summary.failed_count) }}</StatusBadge>
                <template v-else>—</template>
              </span>
            </template>
          </AppReportTable>

          <div class="usage-pager" aria-label="周期汇总分页">
            <div class="usage-pager__left">
              <span>{{ pageRangeLabel }}</span>
              <PageSizeSelect :model-value="periodPageSize" @update:model-value="changePageSize" :options="[10, 20, 50]" />
            </div>
            <AppPagination :page="Math.min(periodPage, totalPeriodPages)" :page-size="periodPageSize" :total="sortedPeriods.length" @page="periodPage = $event" />
          </div>
        </section>
      </template>
    </TabsContent>

    <!-- ==================== 视图二：模型配置 ==================== -->
    <TabsContent as="section" v-if="session.user?.role === 'admin'" value="config" class="usage-view">
      <ModelConfiguration @state="onConfigState" />
    </TabsContent>
  </Tabs>
</template>

<style scoped>
.usage-page {
  --u-in: var(--rs-teal);
  --u-out: var(--rs-sky);
  --u-line: var(--rs-teal-text);
  --u-ok: light-dark(#10b981, #34d399);
  --u-warn: light-dark(#d97706, #f5b041);
  --u-warn-text: light-dark(#b45309, #fbbf24);
  --u-warn-soft: light-dark(rgb(217 119 6 / 0.1), rgb(245 176 65 / 0.13));
  --u-warn-border: light-dark(rgb(217 119 6 / 0.24), rgb(245 176 65 / 0.26));
  --u-err: light-dark(#e11d48, #fb7185);
  --u-slot: var(--surface-muted);
  --u-hover: var(--surface-hover-subtle);
  --u-scroll: light-dark(rgb(0 0 0 / 0.14), rgb(255 255 255 / 0.17));
  --u-scroll-idle: light-dark(rgb(0 0 0 / 0.06), rgb(255 255 255 / 0.07));
  --u-scroll-hover: light-dark(rgb(0 0 0 / 0.28), rgb(255 255 255 / 0.30));

  display: flex;
  flex-direction: column;
  gap: var(--page-section-gap);
  min-width: 0;
  width: 100%;
  padding-bottom: 24px;
  font-variant-numeric: tabular-nums;
}

.usage-view {
  display: flex;
  flex-direction: column;
  gap: var(--page-section-gap);
  min-width: 0;
}

/* 开放式页头 */
.usage-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
}

.usage-head__left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.usage-head h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.025em;
  color: var(--foreground);
}

[data-slot="status-pill"] code {
  font-family: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, monospace;
  font-size: 11px;
  color: var(--foreground);
  font-weight: 560;
}

.usage-status-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--u-ok);
}

.usage-status-dot.is-off { background: var(--muted-foreground); }
.usage-status-dot.is-warn { background: var(--u-warn); }

.usage-seg__dot {
  width: 5.5px;
  height: 5.5px;
  border-radius: 999px;
  background: var(--u-warn);
}

/* 待重启条 */
.usage-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 12px;
  border-radius: 8px;
  font-size: 12px;
  background: var(--u-warn-soft);
  border: 1px solid var(--u-warn-border);
  color: var(--u-warn-text);
}

/* 极简开放式单行筛选栏 */
.usage-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.usage-toolbar__sep {
  width: 1px;
  height: 14px;
  background: var(--border);
  margin: 0 2px;
}

.usage-date-pair {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.usage-date-pair__sep {
  font-size: 11.5px;
  color: var(--muted-foreground);
}

.usage-date-ctrl :deep([data-slot="button"]) {
  height: 28px;
  padding-inline: 9px;
  font-size: 12px;
  border-radius: 7px;
  background: var(--card);
}

.usage-scene-ctrl {
  width: 132px;
}

.usage-scene-ctrl :deep([data-slot="select-trigger"]) {
  height: 28px;
  padding-inline: 9px;
  font-size: 12px;
  border-radius: 7px;
  background: var(--card);
}

.usage-toolbar__right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.usage-dirty {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--u-warn-text);
  white-space: nowrap;
}

.usage-dirty::before {
  content: "";
  width: 5.5px;
  height: 5.5px;
  border-radius: 999px;
  background: var(--u-warn);
}

.usage-apply-btn {
  height: 28px;
  padding-inline: 12px;
  border-radius: 7px;
  background: var(--foreground);
  border-color: var(--foreground);
  color: var(--background);
}

.usage-apply-btn:hover:not(:disabled) {
  background: var(--foreground);
  opacity: 0.88;
}

.usage-loading {
  margin: 0;
  font-size: 12.5px;
  color: var(--muted-foreground);
}

/* 静默元数据行 */
.usage-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: -4px;
  padding: 0 2px;
  font-size: 11.5px;
  color: var(--muted-foreground);
}

.usage-meta__left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}

.usage-meta__left strong {
  color: var(--foreground);
  font-weight: 560;
}

/* 3:1 Bento KPI 概览：Token 复合主卡 + 实际请求独立卡 */
.usage-kpi-bento {
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(220px, 1.05fr);
  gap: 12px;
}

.usage-kpi-token {
  background-color: var(--card);
  background-image: linear-gradient(
    135deg,
    light-dark(rgb(13 148 136 / 0.045), rgb(45 212 191 / 0.075)) 0%,
    transparent 58%
  );
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: var(--surface-radius);
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  padding: clamp(18px, 1.45cqi, 26px) clamp(20px, 1.6cqi, 28px) clamp(16px, 1.35cqi, 24px);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: clamp(16px, 1.3cqi, 24px);
  min-width: 0;
}

.usage-kpi-token__top {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr) minmax(0, 1fr);
  align-items: center;
  gap: var(--surface-gap);
}

.usage-kpi-hero,
.usage-kpi-sub {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.usage-kpi-sub {
  padding-left: 18px;
  border-left: 1px solid var(--border);
}

.usage-kpi__label {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  color: var(--muted-foreground);
  font-weight: 500;
}

.usage-swatch {
  width: 7px;
  height: 7px;
  border-radius: 2px;
  flex-shrink: 0;
}

.usage-swatch.is-total { background: var(--u-line); border-radius: 999px; }
.usage-swatch.is-in { background: var(--u-in); }
.usage-swatch.is-out { background: var(--u-out); }

.usage-kpi__hero-val {
  font-size: clamp(30px, 2.25cqi, 40px);
  font-weight: 660;
  letter-spacing: -0.035em;
  line-height: 1.1;
  color: var(--foreground);
  overflow-wrap: anywhere;
}

.usage-kpi__val {
  font-size: clamp(22px, 1.7cqi, 32px);
  font-weight: 620;
  letter-spacing: -0.025em;
  line-height: 1.15;
  color: var(--foreground);
  overflow-wrap: anywhere;
}

.usage-kpi__hero-val.is-muted,
.usage-kpi__val.is-muted {
  color: var(--muted-foreground);
  font-weight: 500;
}

.usage-kpi-pct {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6.5px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.usage-kpi-pct.is-in {
  background: light-dark(rgb(13 148 136 / 0.1), rgb(45 212 191 / 0.14));
  color: light-dark(#0f766e, #5eead4);
}

.usage-kpi-pct.is-out {
  background: light-dark(rgb(14 165 233 / 0.11), rgb(56 189 248 / 0.15));
  color: light-dark(#0369a1, #7dd3fc);
}

.usage-ratio__track {
  width: 100%;
  height: clamp(6px, 0.5cqi, 9px);
  border-radius: 999px;
  background: var(--u-slot);
  overflow: hidden;
  display: flex;
  gap: 2.5px;
}

.usage-ratio__track i.is-in {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--u-in) 0%, light-dark(#14b8a6, #5eead4) 100%);
}

.usage-ratio__track i.is-out {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--u-out) 0%, light-dark(#38bdf8, #7dd3fc) 100%);
}

.usage-kpi-req {
  background: light-dark(#fafbfc, #1f1f23);
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: var(--surface-radius);
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  padding: clamp(18px, 1.45cqi, 26px) clamp(20px, 1.6cqi, 28px) clamp(16px, 1.35cqi, 24px);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: clamp(12px, 1.1cqi, 20px);
  min-width: 0;
}

.usage-kpi-req__foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.usage-chip-dur {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 6px;
  background: var(--u-slot);
  color: var(--muted-foreground);
  font-size: 11px;
  font-weight: 500;
}

/* 卡片容器 */
.usage-card {
  background: var(--card);
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: var(--surface-radius);
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(0 0 0 / 0.04));
  overflow: hidden;
}

.usage-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: clamp(12px, 1cqi, 16px) clamp(18px, 1.45cqi, 24px);
  border-bottom: 1px solid var(--border);
}

.usage-card__title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
}

.usage-card__head h2 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--foreground);
}

.usage-card__count {
  font-size: 12px;
  color: var(--muted-foreground);
  font-weight: 400;
}

.usage-chart {
  height: clamp(248px, 19cqi, 356px);
  padding: 8px 10px 10px;
}

.usage-empty {
  padding: 40px 24px;
  font-size: 13px;
  color: var(--muted-foreground);
}

/* 自适应平铺表 + 细胶囊滚动条 */
.usage-th {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.th-dot {
  width: 6px;
  height: 6px;
  border-radius: 2px;
}

.th-dot.is-in { background: var(--u-in); opacity: 0.85; }
.th-dot.is-out { background: var(--u-out); opacity: 0.85; }

.usage-card :deep(tbody tr:hover td:first-child) { box-shadow: inset 2px 0 0 var(--muted-foreground); }
.usage-card :deep(tbody tr.is-issue:hover td:first-child) { box-shadow: inset 2px 0 0 var(--u-warn); }
.is-primary { color: var(--foreground); font-weight: 560; }
.is-missing { color: var(--muted-foreground); }
.is-zero { color: var(--muted-foreground); opacity: 0.48; }
.usage-foot-label { color: var(--muted-foreground); font-weight: 560; }

.usage-scene {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--foreground);
  font-weight: 550;
  max-width: 100%;
}

.usage-scene-dot {
  width: 6.5px;
  height: 6.5px;
  border-radius: 999px;
  background: var(--muted-foreground);
  flex-shrink: 0;
}

.usage-scene-dot.is-in { background: var(--u-in); }
.usage-scene-dot.is-out { background: var(--u-out); }
.usage-scene-dot.is-warn { background: var(--u-warn); }

.usage-model-chip {
  display: inline-block;
  max-width: 100%;
  vertical-align: middle;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  background: var(--u-slot);
  border: 1px solid var(--border);
  color: var(--foreground);
}

.usage-date-cell {
  display: inline-flex;
  align-items: baseline;
  gap: 7px;
}

.usage-wk {
  font-size: 11.5px;
  color: var(--muted-foreground);
  font-weight: 400;
}

.usage-total-cell {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 7px;
  width: 100%;
  min-width: 0;
}

.usage-pct {
  font-size: 11px;
  color: var(--muted-foreground);
  font-weight: 400;
  min-width: 34px;
  text-align: right;
  flex-shrink: 0;
}

.usage-stack {
  width: 44px;
  height: 5px;
  border-radius: 999px;
  background: var(--u-slot);
  overflow: hidden;
  flex-shrink: 0;
  display: flex;
}

.usage-stack i.is-in { display: block; height: 100%; background: var(--u-in); }
.usage-stack i.is-out { display: block; height: 100%; background: var(--u-out); }

.usage-total-num {
  min-width: 56px;
  text-align: right;
  color: var(--foreground);
  font-weight: 600;
  flex-shrink: 0;
}

.usage-ratio-ok {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--muted-foreground);
  font-size: 12px;
}

.usage-ratio-ok::before {
  content: "";
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--u-ok);
  opacity: 0.78;
}

/* 分页条 */
.usage-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 12px;
  padding: 8px 18px;
  border-top: 1px solid var(--border);
  font-size: 12px;
  color: var(--muted-foreground);
}

.usage-pager__left {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 980px) {
  .usage-kpi-bento {
    grid-template-columns: 1fr;
  }

  .usage-kpi-token__top {
    grid-template-columns: 1fr;
  }

  .usage-kpi-sub {
    padding-left: 0;
    padding-top: 12px;
    border-left: 0;
    border-top: 1px solid var(--border);
  }
}
</style>
