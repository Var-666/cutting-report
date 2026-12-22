<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { hashKey, useQuery } from '@tanstack/vue-query'
import { useResizeObserver } from '@vueuse/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use, type EChartsType as ECharts } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsOption } from 'echarts'
import { Info, ChevronLeft, ChevronRight } from '@lucide/vue'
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
const pageNumbers = computed(() => {
  const count = totalPeriodPages.value
  const current = Math.min(periodPage.value, count)
  if (count <= 5) return Array.from({ length: count }, (_, idx) => idx + 1)
  const start = Math.max(1, Math.min(current - 2, count - 4))
  return Array.from({ length: 5 }, (_, idx) => start + idx)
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

function sortGlyph(active: boolean, dir: 1 | -1) {
  if (!active) return '↕'
  return dir < 0 ? '↓' : '↑'
}

function changePageSize(value: string) {
  periodPageSize.value = Number(value) || 10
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

  const lineColor = dark ? '#5eead4' : '#0f766e'
  const areaTop = dark ? 'rgba(45, 212, 191, 0.16)' : 'rgba(13, 148, 136, 0.12)'
  const inTop = dark ? 'rgba(45, 212, 191, 0.48)' : 'rgba(20, 184, 166, 0.52)'
  const inBot = dark ? 'rgba(13, 148, 136, 0.16)' : 'rgba(13, 148, 136, 0.20)'
  const outTop = dark ? 'rgba(125, 211, 252, 0.54)' : 'rgba(56, 189, 248, 0.58)'
  const outBot = dark ? 'rgba(2, 132, 199, 0.22)' : 'rgba(14, 165, 233, 0.28)'
  const cardBg = dark ? '#1c1c1f' : '#ffffff'
  const axisLabel = dark ? '#76767f' : '#8e8e98'
  const splitLine = dark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(0, 0, 0, 0.06)'

  chart.setOption<EChartsOption>({
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: chartTheme.vars.value.fontFamily, color: axisLabel },
    tooltip: {
      trigger: 'axis',
      renderMode: 'richText',
      confine: true,
      backgroundColor: chartTheme.vars.value.popoverColor,
      borderColor: chartTheme.vars.value.borderColor,
      textStyle: { color: chartTheme.vars.value.textColor1, fontSize: 12 },
      axisPointer: {
        type: 'line',
        lineStyle: { color: dark ? 'rgba(255,255,255,0.18)' : 'rgba(0,0,0,0.14)', type: 'dashed' },
      },
    },
    grid: { left: 10, right: 14, top: 18, bottom: 8, containLabel: true },
    xAxis: {
      type: 'category',
      data: rows.map(row => (report.value?.granularity === 'day' ? row.period.slice(5) : row.period)),
      axisLine: { lineStyle: { color: splitLine } },
      axisTick: { show: false },
      axisLabel: { color: axisLabel, fontSize: 11, margin: 10 },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { color: axisLabel, fontSize: 11, formatter: formatAxisTick },
      splitLine: { lineStyle: { color: splitLine } },
    },
    series: [
      {
        name: '输入 token',
        type: 'bar',
        stack: 'io',
        barMaxWidth: 20,
        itemStyle: {
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: inTop },
            { offset: 1, color: inBot },
          ]),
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
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: outTop },
            { offset: 1, color: outBot },
          ]),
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
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: areaTop },
            { offset: 1, color: 'rgba(13, 148, 136, 0)' },
          ]),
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
</script>

<template>
  <div class="usage-page" :aria-busy="loading">
    <!-- 开放式页头 -->
    <header class="usage-head">
      <div class="usage-head__left">
        <h1>模型用量</h1>
        <button
          v-if="configState.ready"
          data-slot="status-pill"
          type="button"
          class="usage-status-pill"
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
        </button>
      </div>

      <div v-if="session.user?.role === 'admin'" class="usage-seg" role="tablist" aria-label="视图切换">
        <button
          data-slot="tab-btn"
          type="button"
          role="tab"
          class="usage-seg__btn"
          :class="{ 'is-active': activeTab === 'usage' }"
          :aria-selected="activeTab === 'usage'"
          @click="activeTab = 'usage'"
        >
          用量统计
        </button>
        <button
          data-slot="tab-btn"
          type="button"
          role="tab"
          class="usage-seg__btn"
          :class="{ 'is-active': activeTab === 'config' }"
          :aria-selected="activeTab === 'config'"
          @click="activeTab = 'config'"
        >
          <span>模型配置</span>
          <span v-if="configState.dirty || configState.restartRequired" class="usage-seg__dot" aria-hidden="true" />
        </button>
      </div>
    </header>

    <!-- 待重启提醒（仅在统计视图提示，配置视图自身已展示） -->
    <div v-if="activeTab === 'usage' && configState.restartRequired" class="usage-banner" role="status">
      <span>接口地址、密钥或启用状态已变更，需重启 Web 和 Worker 后生效。</span>
      <button data-slot="banner-link" type="button" class="usage-banner__link" @click="activeTab = 'config'">查看配置</button>
    </div>

    <!-- ==================== 视图一：用量统计 ==================== -->
    <section v-show="activeTab === 'usage'" class="usage-view">
      <!-- 开放式单行筛选栏 -->
      <form class="usage-toolbar" aria-label="用量查询条件" @submit.prevent="query">
        <div class="usage-seg usage-seg--sm" role="group" aria-label="快捷区间">
          <button
            v-for="range in presets"
            :key="range.label"
            data-slot="preset-btn"
            type="button"
            class="usage-seg__btn"
            :class="{ 'is-active': activePreset === range.label }"
            @click="preset(range)"
          >
            {{ range.label }}
          </button>
        </div>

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
              <button data-slot="method-trigger" type="button" class="usage-method-btn">
                <Info :size="13" aria-hidden="true" />
                <span>口径</span>
              </button>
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
                  <span v-if="missingCount" class="usage-pill-warn">缺 {{ number(missingCount) }}</span>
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
              <span v-if="summary.failed_count" class="usage-pill-err">{{ number(summary.failed_count) }} 失败</span>
              <span v-if="summary.average_duration_ms !== null" class="usage-chip-dur">{{ seconds(summary.average_duration_ms) }}</span>
            </div>
          </article>
        </section>

        <!-- 趋势图卡片 -->
        <section class="usage-card" aria-label="消耗趋势">
          <header class="usage-card__head">
            <div class="usage-card__title">
              <h2>消耗趋势</h2>
              <div class="usage-legend" aria-hidden="true">
                <span><i class="lg-line" />总 token</span>
                <span><i class="lg-box is-in" />输入</span>
                <span><i class="lg-box is-out" />输出</span>
              </div>
            </div>
            <div class="usage-seg usage-seg--sm" role="group" aria-label="统计粒度">
              <button
                data-slot="gran-btn"
                type="button"
                class="usage-seg__btn"
                :class="{ 'is-active': report.granularity === 'day' }"
                :disabled="loading"
                @click="changeGranularity('day')"
              >
                每日
              </button>
              <button
                data-slot="gran-btn"
                type="button"
                class="usage-seg__btn"
                :class="{ 'is-active': report.granularity === 'month' }"
                :disabled="loading"
                @click="changeGranularity('month')"
              >
                每月
              </button>
            </div>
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
          <div class="usage-table-scroll">
            <table class="usage-table">
              <colgroup>
                <col style="width: 14%" />
                <col style="width: 20%" />
                <col style="width: 8%" />
                <col style="width: 12%" />
                <col style="width: 12%" />
                <col style="width: 25%" />
                <col style="width: 9%" />
              </colgroup>
              <thead>
                <tr>
                  <th>业务场景</th>
                  <th>模型</th>
                  <th class="is-num is-sortable" :class="{ 'is-sorted': breakdownSort.key === 'calls' }" @click="toggleBreakdownSort('calls')">
                    <span class="usage-th">请求<i class="usage-sort">{{ sortGlyph(breakdownSort.key === 'calls', breakdownSort.dir) }}</i></span>
                  </th>
                  <th class="is-num"><span class="usage-th"><i class="th-dot is-in" />输入</span></th>
                  <th class="is-num"><span class="usage-th"><i class="th-dot is-out" />输出</span></th>
                  <th class="is-num is-sortable" :class="{ 'is-sorted': breakdownSort.key === 'total' }" @click="toggleBreakdownSort('total')">
                    <span class="usage-th">总 token · 占比<i class="usage-sort">{{ sortGlyph(breakdownSort.key === 'total', breakdownSort.dir) }}</i></span>
                  </th>
                  <th class="is-num">未返回</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!sortedBreakdown.length">
                  <td colspan="7" class="usage-td-empty">暂无场景用量</td>
                </tr>
                <tr
                  v-for="row in sortedBreakdown"
                  :key="`${row.scene}::${row.model}`"
                  :class="{ 'is-issue': row.call_count - row.metered_count > 0 }"
                >
                  <td>
                    <span class="usage-scene">
                      <i class="usage-scene-dot" :class="sceneDots[row.scene] || ''" aria-hidden="true" />
                      <span class="truncate" :title="sceneName(row.scene)">{{ sceneName(row.scene) }}</span>
                    </span>
                  </td>
                  <td>
                    <span class="usage-model-chip" :title="row.model || '未记录'">{{ row.model || '未记录' }}</span>
                  </td>
                  <td class="is-num">{{ number(row.call_count) }}</td>
                  <td class="is-num" :class="{ 'is-missing': row.input_tokens === null }">{{ number(row.input_tokens) }}</td>
                  <td class="is-num" :class="{ 'is-missing': row.output_tokens === null }">{{ number(row.output_tokens) }}</td>
                  <td class="is-num">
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
                  </td>
                  <td class="is-num" :class="{ 'is-zero': row.call_count - row.metered_count === 0 }">
                    <span v-if="row.call_count - row.metered_count > 0" class="usage-pill-warn">
                      {{ number(row.call_count - row.metered_count) }}
                    </span>
                    <template v-else>—</template>
                  </td>
                </tr>
              </tbody>
              <tfoot v-if="sortedBreakdown.length">
                <tr>
                  <td colspan="2" class="usage-foot-label">合计</td>
                  <td class="is-num">{{ number(summary.call_count) }}</td>
                  <td class="is-num" :class="{ 'is-missing': summary.input_tokens === null }">{{ number(summary.input_tokens) }}</td>
                  <td class="is-num" :class="{ 'is-missing': summary.output_tokens === null }">{{ number(summary.output_tokens) }}</td>
                  <td class="is-num">
                    <span v-if="summary.total_tokens !== null" class="usage-total-cell">
                      <span class="usage-pct">100%</span>
                      <strong class="usage-total-num">{{ number(summary.total_tokens) }}</strong>
                    </span>
                    <span v-else class="is-missing">—</span>
                  </td>
                  <td class="is-num" :class="{ 'is-zero': !missingCount }">
                    <span v-if="missingCount" class="usage-pill-warn">{{ number(missingCount) }}</span>
                    <template v-else>—</template>
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
        </section>

        <!-- 周期汇总（自适应列宽 + 分页） -->
        <section v-if="series.length" class="usage-card" aria-label="周期汇总">
          <header class="usage-card__head">
            <div class="usage-card__title">
              <h2>周期汇总</h2>
              <span class="usage-card__count">{{ sortedPeriods.length }} {{ report.granularity === 'day' ? '天' : '个月' }}</span>
            </div>
          </header>
          <div class="usage-table-scroll is-tall">
            <table class="usage-table">
              <colgroup>
                <col style="width: 18%" />
                <col style="width: 8%" />
                <col style="width: 13%" />
                <col style="width: 13%" />
                <col style="width: 24%" />
                <col style="width: 15%" />
                <col style="width: 9%" />
              </colgroup>
              <thead>
                <tr>
                  <th class="is-sortable" :class="{ 'is-sorted': periodSort.key === 'period' }" @click="togglePeriodSort('period')">
                    <span class="usage-th">统计周期<i class="usage-sort">{{ sortGlyph(periodSort.key === 'period', periodSort.dir) }}</i></span>
                  </th>
                  <th class="is-num is-sortable" :class="{ 'is-sorted': periodSort.key === 'calls' }" @click="togglePeriodSort('calls')">
                    <span class="usage-th">请求<i class="usage-sort">{{ sortGlyph(periodSort.key === 'calls', periodSort.dir) }}</i></span>
                  </th>
                  <th class="is-num"><span class="usage-th"><i class="th-dot is-in" />输入</span></th>
                  <th class="is-num"><span class="usage-th"><i class="th-dot is-out" />输出</span></th>
                  <th class="is-num is-sortable" :class="{ 'is-sorted': periodSort.key === 'total' }" @click="togglePeriodSort('total')">
                    <span class="usage-th">总 token<i class="usage-sort">{{ sortGlyph(periodSort.key === 'total', periodSort.dir) }}</i></span>
                  </th>
                  <th class="is-num">已返回 / 请求</th>
                  <th class="is-num">失败</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in pagedPeriods"
                  :key="row.period"
                  :class="{
                    'is-issue': (row.metered_count !== null && row.call_count !== null && row.metered_count < row.call_count)
                      || (row.failed_count !== null && row.failed_count > 0),
                  }"
                >
                  <td class="is-primary">
                    <span v-if="report.granularity === 'day'" class="usage-date-cell" :title="formatChineseDate(row.period)">
                      <span>{{ shortDate(row.period) }}</span>
                      <span class="usage-wk">{{ weekday(row.period) }}</span>
                    </span>
                    <span v-else>{{ formatChineseMonth(row.period) }}</span>
                  </td>
                  <td class="is-num">{{ number(row.call_count) }}</td>
                  <td class="is-num" :class="{ 'is-missing': row.input_tokens === null }">{{ number(row.input_tokens) }}</td>
                  <td class="is-num" :class="{ 'is-missing': row.output_tokens === null }">{{ number(row.output_tokens) }}</td>
                  <td class="is-num">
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
                  </td>
                  <td class="is-num">
                    <span
                      v-if="row.metered_count !== null && row.call_count !== null && row.metered_count < row.call_count"
                      class="usage-pill-warn"
                    >
                      {{ number(row.metered_count) }} / {{ number(row.call_count) }}
                    </span>
                    <span v-else class="usage-ratio-ok">{{ number(row.metered_count) }} / {{ number(row.call_count) }}</span>
                  </td>
                  <td class="is-num" :class="{ 'is-zero': !row.failed_count }">
                    <span v-if="row.failed_count && row.failed_count > 0" class="usage-pill-err">{{ number(row.failed_count) }}</span>
                    <template v-else>—</template>
                  </td>
                </tr>
              </tbody>
              <tfoot>
                <tr>
                  <td class="usage-foot-label">区间合计</td>
                  <td class="is-num">{{ number(summary.call_count) }}</td>
                  <td class="is-num" :class="{ 'is-missing': summary.input_tokens === null }">{{ number(summary.input_tokens) }}</td>
                  <td class="is-num" :class="{ 'is-missing': summary.output_tokens === null }">{{ number(summary.output_tokens) }}</td>
                  <td class="is-num">
                    <strong v-if="summary.total_tokens !== null" class="usage-total-num">{{ number(summary.total_tokens) }}</strong>
                    <span v-else class="is-missing">—</span>
                  </td>
                  <td class="is-num">
                    <span v-if="missingCount" class="usage-pill-warn">{{ number(summary.metered_count) }} / {{ number(summary.call_count) }}</span>
                    <span v-else class="usage-ratio-ok">{{ number(summary.metered_count) }} / {{ number(summary.call_count) }}</span>
                  </td>
                  <td class="is-num" :class="{ 'is-zero': !summary.failed_count }">
                    <span v-if="summary.failed_count > 0" class="usage-pill-err">{{ number(summary.failed_count) }}</span>
                    <template v-else>—</template>
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>

          <div class="usage-pager" aria-label="周期汇总分页">
            <div class="usage-pager__left">
              <span>{{ pageRangeLabel }}</span>
              <select
                class="usage-pager__size"
                :value="String(periodPageSize)"
                aria-label="每页条数"
                @change="changePageSize(($event.target as HTMLSelectElement).value)"
              >
                <option value="10">10 条 / 页</option>
                <option value="20">20 条 / 页</option>
                <option value="50">50 条 / 页</option>
              </select>
            </div>
            <div class="usage-pager__nav">
              <button
                data-slot="page-btn"
                type="button"
                class="usage-pg-btn"
                :disabled="periodPage <= 1"
                aria-label="上一页"
                @click="periodPage = Math.max(1, periodPage - 1)"
              >
                <ChevronLeft :size="14" />
              </button>
              <button
                v-for="num in pageNumbers"
                :key="num"
                data-slot="page-btn"
                type="button"
                class="usage-pg-btn"
                :class="{ 'is-active': num === periodPage }"
                @click="periodPage = num"
              >
                {{ num }}
              </button>
              <button
                data-slot="page-btn"
                type="button"
                class="usage-pg-btn"
                :disabled="periodPage >= totalPeriodPages"
                aria-label="下一页"
                @click="periodPage = Math.min(totalPeriodPages, periodPage + 1)"
              >
                <ChevronRight :size="14" />
              </button>
            </div>
          </div>
        </section>
      </template>
    </section>

    <!-- ==================== 视图二：模型配置 ==================== -->
    <section v-if="session.user?.role === 'admin'" v-show="activeTab === 'config'" class="usage-view">
      <ModelConfiguration @state="onConfigState" />
    </section>
  </div>
</template>

<style scoped>
.usage-page {
  --u-in: light-dark(#0d9488, #2dd4bf);
  --u-out: light-dark(#0ea5e9, #38bdf8);
  --u-line: light-dark(#0f766e, #5eead4);
  --u-ok: light-dark(#10b981, #34d399);
  --u-warn: light-dark(#d97706, #f5b041);
  --u-warn-text: light-dark(#b45309, #fbbf24);
  --u-warn-soft: light-dark(rgb(217 119 6 / 0.1), rgb(245 176 65 / 0.13));
  --u-warn-border: light-dark(rgb(217 119 6 / 0.24), rgb(245 176 65 / 0.26));
  --u-err: light-dark(#e11d48, #fb7185);
  --u-err-soft: light-dark(rgb(225 29 72 / 0.09), rgb(251 113 133 / 0.14));
  --u-slot: light-dark(#f3f4f6, rgb(255 255 255 / 0.065));
  --u-hover: light-dark(rgb(0 0 0 / 0.032), rgb(255 255 255 / 0.04));
  --u-scroll: light-dark(rgb(0 0 0 / 0.14), rgb(255 255 255 / 0.17));
  --u-scroll-idle: light-dark(rgb(0 0 0 / 0.06), rgb(255 255 255 / 0.07));
  --u-scroll-hover: light-dark(rgb(0 0 0 / 0.28), rgb(255 255 255 / 0.30));

  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  width: 100%;
  padding-bottom: 24px;
  font-variant-numeric: tabular-nums;
}

.usage-view {
  display: flex;
  flex-direction: column;
  gap: 14px;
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
  font-size: 20px;
  font-weight: 650;
  letter-spacing: -0.025em;
  color: var(--foreground);
}

.usage-status-pill {
  appearance: none;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--muted-foreground);
  font: inherit;
  font-size: 11.5px;
  height: 23px;
  padding: 0 9px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  transition: background 0.12s, border-color 0.12s, color 0.12s;
}

.usage-status-pill:hover {
  background: var(--card);
  border-color: var(--border);
  color: var(--foreground);
}

.usage-status-pill code {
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

/* 纤细轻量分段切换 */
.usage-seg {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: 7px;
  background: var(--u-slot);
  gap: 1px;
}

.usage-seg__btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--muted-foreground);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  height: 24px;
  padding: 0 11px;
  border-radius: 5.5px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  transition: background 0.12s, color 0.12s, box-shadow 0.12s;
}

.usage-seg__btn:hover:not(:disabled) { color: var(--foreground); }
.usage-seg__btn:disabled { opacity: 0.45; cursor: not-allowed; }
.usage-seg__btn.is-active {
  background: var(--card);
  color: var(--foreground);
  font-weight: 600;
  box-shadow: 0 1px 2px light-dark(rgb(0 0 0 / 0.06), rgb(0 0 0 / 0.28));
}

.usage-seg--sm .usage-seg__btn {
  height: 22px;
  padding: 0 9px;
  font-size: 11.5px;
  border-radius: 5px;
}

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

.usage-banner__link {
  appearance: none;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 11.5px;
  font-weight: 600;
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
  white-space: nowrap;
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

.usage-method-btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--muted-foreground);
  font: inherit;
  font-size: 11.5px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 5px;
  border-radius: 5px;
  cursor: pointer;
}

.usage-method-btn:hover {
  background: var(--u-hover);
  color: var(--foreground);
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
  border-radius: 14px;
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  padding: 18px 20px 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 16px;
  min-width: 0;
}

.usage-kpi-token__top {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr) minmax(0, 1fr);
  align-items: center;
  gap: 16px;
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
  font-size: 30px;
  font-weight: 660;
  letter-spacing: -0.035em;
  line-height: 1.1;
  color: var(--foreground);
  overflow-wrap: anywhere;
}

.usage-kpi__val {
  font-size: 22px;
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
  height: 6px;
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
  border-radius: 14px;
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  padding: 18px 20px 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 12px;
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
  border-radius: 12px;
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(0 0 0 / 0.04));
  overflow: hidden;
}

.usage-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: 12px 18px;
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

.usage-legend {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  font-size: 11.5px;
  color: var(--muted-foreground);
}

.usage-legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.lg-line {
  width: 11px;
  height: 2px;
  border-radius: 999px;
  background: var(--u-line);
}

.lg-box {
  width: 7px;
  height: 7px;
  border-radius: 2px;
}

.lg-box.is-in { background: var(--u-in); opacity: 0.72; }
.lg-box.is-out { background: var(--u-out); opacity: 0.76; }

.usage-chart {
  height: 248px;
  padding: 8px 10px 10px;
}

.usage-empty {
  padding: 40px 24px;
  font-size: 13px;
  color: var(--muted-foreground);
}

/* 自适应平铺表 + 细胶囊滚动条 */
.usage-table-scroll {
  overflow-x: auto;
  overflow-y: visible;
  scrollbar-width: thin;
  scrollbar-color: var(--u-scroll-idle) transparent;
}

.usage-table-scroll.is-tall {
  overflow-y: auto;
  max-height: 520px;
}

.usage-card:hover .usage-table-scroll {
  scrollbar-color: var(--u-scroll) transparent;
}

.usage-table-scroll::-webkit-scrollbar { width: 6px; height: 6px; }
.usage-table-scroll::-webkit-scrollbar-track { background: transparent; }
.usage-table-scroll::-webkit-scrollbar-corner { background: transparent; }
.usage-table-scroll::-webkit-scrollbar-button { display: none; width: 0; height: 0; }
.usage-table-scroll::-webkit-scrollbar-thumb {
  background-color: var(--u-scroll-idle);
  border-radius: 999px;
}
.usage-card:hover .usage-table-scroll::-webkit-scrollbar-thumb { background-color: var(--u-scroll); }
.usage-table-scroll::-webkit-scrollbar-thumb:hover { background-color: var(--u-scroll-hover); }

.usage-table {
  width: 100%;
  min-width: 680px;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  font-size: 12.5px;
}

.usage-table thead th {
  position: sticky;
  top: 0;
  z-index: 2;
  background: var(--card);
  text-align: left;
  font-size: 11px;
  font-weight: 500;
  color: var(--muted-foreground);
  letter-spacing: 0.015em;
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
  user-select: none;
}

.usage-table thead th.is-num,
.usage-table tbody td.is-num,
.usage-table tfoot td.is-num { text-align: right; }

.usage-table thead th.is-sortable { cursor: pointer; transition: color 0.12s; }
.usage-table thead th.is-sortable:hover,
.usage-table thead th.is-sorted { color: var(--foreground); }
.usage-table thead th.is-sorted { font-weight: 600; }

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

.usage-sort {
  font-style: normal;
  font-size: 10px;
  opacity: 0.48;
}

.usage-table thead th.is-sorted .usage-sort { opacity: 1; }

.usage-table thead th:first-child,
.usage-table tbody td:first-child,
.usage-table tfoot td:first-child { padding-left: 18px; }

.usage-table thead th:last-child,
.usage-table tbody td:last-child,
.usage-table tfoot td:last-child { padding-right: 18px; }

.usage-table tbody td {
  height: 44px;
  padding: 0 12px;
  border-bottom: 1px solid var(--border);
  color: var(--muted-foreground);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.usage-table tbody tr:last-child td { border-bottom: 0; }
.usage-table tbody tr:hover td { background: var(--u-hover); }
.usage-table tbody tr:hover td:first-child { box-shadow: inset 2px 0 0 var(--muted-foreground); }
.usage-table tbody tr.is-issue:hover td:first-child { box-shadow: inset 2px 0 0 var(--u-warn); }

.usage-table td.is-primary { color: var(--foreground); font-weight: 560; }
.usage-table td.is-missing { color: var(--muted-foreground); }
.usage-table td.is-zero { color: var(--muted-foreground); opacity: 0.48; }
.usage-td-empty { text-align: center; color: var(--muted-foreground); padding: 28px 12px; }

.usage-table tfoot td {
  position: sticky;
  bottom: 0;
  z-index: 2;
  height: 40px;
  padding: 0 12px;
  border-top: 1px solid var(--border);
  background: light-dark(#f9fafb, #222226);
  font-size: 12px;
  font-weight: 600;
  color: var(--foreground);
  white-space: nowrap;
}

.usage-foot-label { color: var(--muted-foreground); font-weight: 560; }
.usage-table tfoot td.is-zero { color: var(--muted-foreground); font-weight: 400; opacity: 0.5; }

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
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  background: var(--u-slot);
  border: 1px solid var(--border);
  font-family: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, monospace;
  font-size: 11px;
  color: var(--foreground);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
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

.usage-pill-warn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--u-warn-soft);
  border: 1px solid var(--u-warn-border);
  color: var(--u-warn-text);
  font-size: 11px;
  font-weight: 600;
}

.usage-pill-err {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--u-err-soft);
  color: var(--u-err);
  font-size: 11px;
  font-weight: 600;
}

/* 分页条 */
.usage-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 12px;
  padding: 9px 18px;
  border-top: 1px solid var(--border);
  font-size: 12px;
  color: var(--muted-foreground);
}

.usage-pager__left {
  display: flex;
  align-items: center;
  gap: 10px;
}

.usage-pager__size {
  width: auto;
  height: 24px;
  padding: 0 8px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--card);
  color: var(--foreground);
  font-size: 11.5px;
}

.usage-pager__nav {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.usage-pg-btn {
  appearance: none;
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted-foreground);
  font: inherit;
  font-size: 12px;
  min-width: 26px;
  height: 26px;
  padding: 0 6px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.12s, color 0.12s, border-color 0.12s;
}

.usage-pg-btn:hover:not(:disabled) {
  background: var(--u-hover);
  color: var(--foreground);
}

.usage-pg-btn.is-active {
  background: var(--u-slot);
  border-color: var(--border);
  color: var(--foreground);
  font-weight: 600;
}

.usage-pg-btn:disabled { opacity: 0.35; cursor: not-allowed; }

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
