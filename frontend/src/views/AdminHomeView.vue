<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import { RouterLink } from 'vue-router'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use, type EChartsType as ECharts } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsOption } from 'echarts'
import { RefreshCw, Zap, Wind, PlugZap, ArrowUpRight } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { useChartPalette, chartLabelSize } from '@/theme/reportVariables'
import { useAppStore } from '@/store/modules/app'
import { useThemeStore } from '@/store/modules/theme'
import { reportAsyncError } from '@/api/browserObservations.ts'
import { getAlarmStatus, listAlarmIncidents } from '@/api/alarms.ts'
import { getEnergyMonth } from '@/api/energy.ts'
import { getLeadershipReport } from '@/api/cutting.ts'
import { cuttingOverviewFreshness } from '@/api/productionOverview.ts'
import { reportToday } from '@/api/reportDates.ts'
import { REPORT_POLL_LIMIT, reportIsRefreshing, waitForReportPoll, type ReportReadMode } from '@/api/reportRequests'
import { formatChineseDateTime, formatChineseMonth, formatDuration } from '@/utils/dateDisplay.ts'
import { formatDeviceDisplay } from '@/utils/deviceDisplay.ts'
import { comparisonChange } from '@/utils/comparisonMetrics'
import { deviceSelection } from '@/state/devices.ts'
import { can } from '@/state/session'
import type { LeadershipReport } from '@/types/reports'
import type { EnergyMonthReport } from '@/types/energy'
import type { AlarmIncident, AlarmStatus } from '@/types/alarms'

use([BarChart, LineChart, GridComponent, TooltipComponent, CanvasRenderer])

const app = useAppStore()
const themeStore = useThemeStore()
const theme = useChartPalette()

const reportDate = ref(reportToday())
const reportMonth = computed(() => reportDate.value.slice(0, 7))
const currentLineName = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.name || '切割产线')

const overviewLoading = ref(true)
const energyLoading = ref(true)
const alarmLoading = ref(true)
const overview = ref<LeadershipReport | null>(null)
const energy = ref<EnergyMonthReport | null>(null)
const alarmStatus = ref<AlarmStatus | null>(null)
const incidents = ref<AlarmIncident[]>([])
const updatedAt = ref('')

const moduleLabels = { production: '生产统计', energy: '能耗', alarms: '最近告警' }
type Module = keyof typeof moduleLabels
const moduleErrors = ref<Partial<Record<Module, string>>>({})
const error = computed(() => (Object.keys(moduleErrors.value) as Module[]).map(key => moduleLabels[key]).join('、'))
const overviewPreparing = ref(false)
const overviewFreshness = ref(cuttingOverviewFreshness(null))
const requests = new Map<Module, AbortController>()
const anyLoading = computed(() => overviewLoading.value || energyLoading.value || alarmLoading.value)

const trendElement = ref<HTMLElement | null>(null)
let trendChart: ECharts | null = null

const total = computed(() => overview.value?.current_month_total || { task_count: 0, cut_length_m: 0, work_time_seconds: 0 })
const dailyRecords = computed(() => [...(overview.value?.daily_records || [])].sort((a, b) => a.period_start.localeCompare(b.period_start)))
const activeDays = computed(() => overview.value?.active_day_count ?? 0)
const elapsedDays = computed(() => Number(reportDate.value.slice(8)))
const idleDays = computed(() => Math.max(0, elapsedDays.value - activeDays.value))
const activeRatio = computed(() => (elapsedDays.value ? Math.round((activeDays.value / elapsedDays.value) * 100) : 0))

const energySummary = computed<Partial<EnergyMonthReport['summary']>>(() => energy.value?.summary || {})
const energyConnected = computed(() => energy.value?.energy_connected !== false)
const electricity = computed(() => energySummary.value.electricity?.value)
const gas = computed(() => energySummary.value.gas?.value)

const workSeconds = computed(() => overview.value?.current_month_total.work_time_seconds ?? null)
const workHours = computed(() => (workSeconds.value == null ? null : Math.floor(workSeconds.value / 3600)))
const workMinutes = computed(() => (workSeconds.value == null ? null : String(Math.floor((workSeconds.value % 3600) / 60)).padStart(2, '0')))

const last7 = computed(() => dailyRecords.value.slice(-7))
const lenSpark = computed(() => {
  const rows = last7.value
  const positive = rows.map(r => r.cut_length_m).filter((v): v is number => v !== null && v > 0)
  const max = Math.max(...positive, 1)
  return rows.map((r, i) => {
    const val = r.cut_length_m
    return {
      key: r.period_start,
      title: val === null ? `${r.period_start.slice(5)} · 暂无数据` : `${r.period_start.slice(5)} · ${val.toFixed(1)} 米`,
      height: val !== null && val > 0 ? Math.max(16, Math.round((val / max) * 100)) : 8,
      muted: val === null || val <= 0,
      last: i === rows.length - 1,
    }
  })
})
const taskSpark = computed(() => {
  const rows = last7.value
  const max = Math.max(...rows.map(r => r.task_count), 1)
  return rows.map((r, i) => ({
    key: r.period_start,
    title: `${r.period_start.slice(5)} · ${r.task_count} 项`,
    height: r.task_count > 0 ? Math.max(16, Math.round((r.task_count / max) * 100)) : 8,
    muted: r.task_count <= 0,
    last: i === rows.length - 1,
  }))
})
const hoursSpark = computed(() => {
  const rows = last7.value.map(r => (r.work_time_seconds == null ? null : r.work_time_seconds / 3600))
  const valid = rows.filter((v): v is number => v !== null)
  if (!valid.length) return null
  const max = Math.max(...valid, 0.1)
  const pts: { x: number; y: number; value: number }[] = []
  rows.forEach((v, i) => {
    if (v === null) return
    const x = rows.length === 1 ? 90 : (i / (rows.length - 1)) * 174 + 3
    const y = 22 - (v / max) * 18
    pts.push({ x, y, value: v })
  })
  if (!pts.length) return null
  const line = pts.map((p, idx) => `${idx === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
  const last = pts[pts.length - 1]
  const first = pts[0]
  const area = pts.length > 1 ? `${line} L${last.x.toFixed(1)},25 L${first.x.toFixed(1)},25 Z` : ''
  return { line, area, last }
})

function deltaBadge(percent: number | null | undefined) {
  const change = comparisonChange(percent)
  if (!change) return null
  if (change.direction === 'flat') return { text: '持平', down: false, flat: true }
  return { text: `${change.direction === 'up' ? '+' : '-'}${change.value}%`, down: change.direction === 'down', flat: false }
}

const lengthDelta = computed(() => deltaBadge(overview.value?.comparison_metrics.cut_length_m))
const taskDelta = computed(() => deltaBadge(overview.value?.comparison_metrics.task_count))
const timeDelta = computed(() => deltaBadge(overview.value?.comparison_metrics.work_time_seconds))

const statusPill = computed(() => {
  if (!overview.value) return ''
  if (moduleErrors.value.production) return '刷新失败'
  if (overviewLoading.value || overviewFreshness.value.refreshing) return '正在更新'
  if (overview.value.source_mode === 'demo') return '演示数据'
  if (overviewFreshness.value.stale) return '历史结果'
  if (total.value.task_count === 0) return '本月无记录'
  return ''
})

// 本月活跃日历
const calendarDays = computed(() => {
  const [yearStr, monthStr] = reportMonth.value.split('-')
  const year = Number(yearStr)
  const month = Number(monthStr)
  const firstDay = new Date(year, month - 1, 1).getDay()
  const leadingBlanks = (firstDay + 6) % 7
  const daysInMonth = new Date(year, month, 0).getDate()
  const recordMap = new Map<number, (typeof dailyRecords.value)[number]>()
  for (const row of dailyRecords.value) {
    if (!row.period_start.startsWith(reportMonth.value)) continue
    const day = Number(row.period_start.slice(8, 10))
    recordMap.set(day, row)
  }
  const positive = [...recordMap.values()].map(v => v.cut_length_m).filter((v): v is number => v !== null && v > 0)
  const maxLen = Math.max(...positive, 1)

  const cells: {
    key: string
    day: number | null
    level: number
    future: boolean
    today: boolean
    dateLabel: string
    details: string
  }[] = []
  for (let i = 0; i < leadingBlanks; i++) {
    cells.push({ key: `b-${i}`, day: null, level: 0, future: false, today: false, dateLabel: '', details: '' })
  }
  for (let d = 1; d <= daysInMonth; d++) {
    const future = d > elapsedDays.value
    const rec = recordMap.get(d)
    const length = rec?.cut_length_m ?? null
    const tasks = rec?.task_count ?? 0
    const hasActivity = (length !== null && length > 0) || tasks > 0
    const ratio = length !== null ? length / maxLen : 0
    const level = future || !hasActivity
      ? 0
      : length === null || length <= 0 || ratio < 0.35 ? 1 : ratio < 0.62 ? 2 : ratio < 0.85 ? 3 : 4
    const lenText = length !== null ? `${length.toLocaleString('zh-CN', { maximumFractionDigits: 1 })} 米` : '--'
    const dateLabel = `${month}月${d}日`
    const details = hasActivity
      ? `任务 ${tasks} 项 · 切割 ${lenText} · 工时 ${formatDuration(rec?.work_time_seconds)}`
      : '无生产记录'
    cells.push({ key: `d-${d}`, day: d, level, future, today: d === elapsedDays.value, dateLabel, details })
  }
  return cells
})

const severityText: Record<string, string> = { critical: '严重', high: '高', medium: '一般', low: '提示' }
const openAlarmCount = computed(() => incidents.value.filter(item => item.status === 'open').length)

function sevClass(severity: string) {
  if (severity === 'critical' || severity === 'high') return 'is-high'
  if (severity === 'medium') return 'is-mid'
  return 'is-low'
}

function resizeCharts() { trendChart?.resize() }
const chartResizeObserver = new ResizeObserver(resizeCharts)
watch(trendElement, element => {
  chartResizeObserver.disconnect()
  if (element) chartResizeObserver.observe(element)
}, { flush: 'post' })

function renderCharts() {
  if (!trendElement.value || !overview.value || !dailyRecords.value.length) {
    if (trendChart) {
      trendChart.dispose()
      trendChart = null
    }
    return
  }
  const dark = themeStore.darkMode
  trendChart ||= init(trendElement.value)
  const rows = last7.value
  const tealTop = dark ? 'rgba(94, 234, 212, 0.50)' : 'rgba(20, 184, 166, 0.52)'
  const tealBot = dark ? 'rgba(45, 212, 191, 0.16)' : 'rgba(13, 148, 136, 0.16)'
  const sky = dark ? '#38bdf8' : '#0ea5e9'
  const skyArea = dark ? 'rgba(56, 189, 248, 0.14)' : 'rgba(14, 165, 233, 0.11)'
  const cardBg = dark ? '#1c1c1f' : '#ffffff'
  const axisColor = dark ? '#82828d' : '#6b7280'
  const axisRight = dark ? '#5a5a64' : '#9ca3af'
  const gridColor = dark ? 'rgba(255, 255, 255, 0.065)' : 'rgba(15, 23, 42, 0.065)'

  trendChart.setOption<EChartsOption>({
    animationDuration: app.reducedMotion ? 0 : 280,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: theme.value.fontFamily, color: axisColor },
    tooltip: {
      trigger: 'axis',
      renderMode: 'richText',
      confine: true,
      backgroundColor: theme.value.popoverColor,
      borderColor: theme.value.borderColor,
      textStyle: { color: theme.value.textColor1, fontSize: chartLabelSize },
      axisPointer: {
        type: 'line',
        lineStyle: { color: dark ? 'rgba(255,255,255,0.18)' : 'rgba(15,23,42,0.16)', type: 'dashed' },
      },
    },
    grid: { left: 48, right: 44, top: 18, bottom: 26 },
    xAxis: {
      type: 'category',
      data: rows.map(item => item.period_start.slice(5)),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: gridColor } },
      axisLabel: { color: axisColor, fontSize: 11, margin: 10 },
    },
    yAxis: [
      {
        type: 'value',
        splitNumber: 3,
        splitLine: { lineStyle: { color: gridColor } },
        axisLabel: { color: axisColor, fontSize: 11 },
      },
      {
        type: 'value',
        splitNumber: 3,
        splitLine: { show: false },
        axisLabel: { color: axisRight, fontSize: 11, formatter: '{value}h' },
      },
    ],
    series: [
      {
        name: '切割长度（米）',
        type: 'bar',
        barMaxWidth: 28,
        data: rows.map(item => (item.cut_length_m === null ? null : Number(item.cut_length_m.toFixed(1)))),
        itemStyle: {
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: tealTop },
            { offset: 1, color: tealBot },
          ]),
          borderRadius: [5, 5, 0, 0],
        },
      },
      {
        name: '设备工时（小时）',
        type: 'line',
        yAxisIndex: 1,
        smooth: 0.35,
        symbol: 'circle',
        symbolSize: 6,
        data: rows.map(item => (item.work_time_seconds == null ? null : Number((item.work_time_seconds / 3600).toFixed(1)))),
        lineStyle: { color: sky, width: 2 },
        itemStyle: { color: cardBg, borderColor: sky, borderWidth: 1.8 },
        areaStyle: {
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: skyArea },
            { offset: 1, color: 'rgba(14, 165, 233, 0)' },
          ]),
        },
      },
    ],
  }, true)
}

async function readModule<T>(
  key: Module,
  loading: Ref<boolean>,
  mode: ReportReadMode,
  read: (signal: AbortSignal, mode: ReportReadMode, preparing: () => void) => Promise<T>,
  apply: (data: T) => boolean | void,
) {
  requests.get(key)?.abort()
  const controller = new AbortController()
  const { signal } = controller
  const lineId = deviceSelection.id
  const current = () => !signal.aborted && deviceSelection.id === lineId
  requests.set(key, controller)
  delete moduleErrors.value[key]
  loading.value = true
  const preparing = () => { if (key === 'production' && current()) overviewPreparing.value = true }
  try {
    let data = await read(signal, mode, preparing)
    for (let attempt = 0; current(); attempt++) {
      const refreshing = apply(data)
      loading.value = false
      if (!refreshing) return
      if (attempt >= REPORT_POLL_LIMIT) throw new Error('已停止自动检查')
      await waitForReportPoll(signal)
      if (!current()) return
      data = await read(signal, 'poll', preparing)
    }
  } catch (caught) {
    if (current() && (!(caught instanceof Error) || caught.name !== 'AbortError')) moduleErrors.value[key] = '读取失败'
  } finally {
    if (requests.get(key) === controller) requests.delete(key)
    if (current()) {
      loading.value = false
      if (key === 'production') overviewPreparing.value = false
    }
  }
}

function stampUpdated() {
  const now = new Date()
  updatedAt.value = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
}

async function loadDashboard(retry = false) {
  const previousMonth = reportMonth.value
  reportDate.value = reportToday()
  const month = reportMonth.value
  const monthChanged = month !== previousMonth
  if (monthChanged) {
    overview.value = null
    energy.value = null
    overviewFreshness.value = cuttingOverviewFreshness(null)
  }
  const shouldRead = (key: Module, loading: Ref<boolean>) => !retry || Boolean(moduleErrors.value[key] && !loading.value)
  const mode = retry && !monthChanged ? 'refresh' : 'read'
  const pending: Promise<void>[] = []
  if (monthChanged || shouldRead('production', overviewLoading)) {
    pending.push(readModule(
      'production',
      overviewLoading,
      mode,
      (signal, readMode, onPreparing) => getLeadershipReport(month, { signal, mode: readMode, onPreparing }),
      data => {
        overviewFreshness.value = cuttingOverviewFreshness(data)
        const state = overviewFreshness.value
        overviewPreparing.value = state.preparing && state.refreshing
        if (!state.preparing) overview.value = data
        if (!state.refreshing && (state.refreshFailed || state.preparing)) throw new Error('生产统计未更新')
        return state.refreshing
      },
    ))
  }
  if (monthChanged || shouldRead('energy', energyLoading)) {
    pending.push(readModule(
      'energy',
      energyLoading,
      mode,
      (signal, readMode) => getEnergyMonth(month, { signal, mode: readMode }),
      data => {
        energy.value = data
        if (data.meta?.report_data.refresh_failed && !reportIsRefreshing(data)) throw new Error('能耗未更新')
        return reportIsRefreshing(data)
      },
    ))
  }
  if (shouldRead('alarms', alarmLoading)) {
    pending.push(readModule(
      'alarms',
      alarmLoading,
      'read',
      signal => Promise.all([getAlarmStatus({ signal }), listAlarmIncidents({ limit: 4 }, { signal })]),
      ([status, rows]) => { alarmStatus.value = status; incidents.value = rows },
    ))
  }
  await Promise.all(pending)
  stampUpdated()
}

watch([theme, () => themeStore.darkMode, () => app.reducedMotion, trendElement, overview], renderCharts, { flush: 'post' })

onMounted(() => { loadDashboard().catch(reportAsyncError) })
onBeforeUnmount(() => {
  requests.forEach(controller => controller.abort())
  chartResizeObserver.disconnect()
  trendChart?.dispose()
})
</script>

<template>
  <div class="cut-home">
    <!-- 开放式页头 -->
    <header class="cut-head">
      <div class="cut-head__left">
        <h1>产线概览</h1>
        <span class="cut-line-pill">
          <i aria-hidden="true" />
          <span>{{ currentLineName }} · {{ formatChineseMonth(reportMonth) }}</span>
        </span>
        <span v-if="statusPill" class="cut-status-chip">{{ statusPill }}</span>
      </div>
      <div class="cut-head__right">
        <span v-if="updatedAt" class="cut-updated">更新于 {{ updatedAt }}</span>
        <button data-slot="refresh-btn" type="button" class="cut-refresh-btn" :disabled="anyLoading" @click="loadDashboard(false)">
          <RefreshCw :size="13" :class="{ 'animate-spin': anyLoading }" aria-hidden="true" />
          <span>刷新</span>
        </button>
      </div>
    </header>

    <FeedbackAlert v-if="error" title="部分概览数据读取失败" severity="error" role="alert">
      <div class="flex flex-wrap items-center gap-3">
        <span>{{ error }}未能更新</span>
        <Button size="sm" variant="outline" @click="loadDashboard(true)">重试失败项目</Button>
      </div>
    </FeedbackAlert>

    <!-- 3:1 Bento 核心指标区 -->
    <section class="cut-bento" aria-label="本月生产概况">
      <article class="cut-prod-card">
        <div class="cut-kpi-col">
          <div class="cut-kpi-lbl">
            <i class="cut-sw is-teal" aria-hidden="true" />
            <span>切割长度</span>
            <span v-if="overview && lengthDelta" class="cut-delta" :class="{ 'is-down': lengthDelta.down, 'is-flat': lengthDelta.flat }">
              {{ lengthDelta.text }}
            </span>
          </div>
          <Skeleton v-if="(overviewLoading || overviewPreparing) && !overview" class="h-9 w-36" />
          <div v-else class="cut-kpi-row">
            <strong class="cut-hero-val" :class="{ 'is-muted': !overview || total.cut_length_m === null || total.cut_length_m === 0 }">
              {{ overview && total.cut_length_m !== null ? total.cut_length_m.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : '—' }}
            </strong>
            <span v-if="overview && total.cut_length_m !== null" class="cut-unit">米</span>
          </div>
          <div class="cut-spark-bars" aria-hidden="true">
            <i
              v-for="bar in lenSpark"
              :key="bar.key"
              :title="bar.title"
              :class="{ 'is-last': bar.last, 'is-muted': bar.muted }"
              :style="{ height: `${bar.height}%` }"
            />
          </div>
        </div>

        <div class="cut-kpi-col">
          <div class="cut-kpi-lbl">
            <i class="cut-sw is-slate" aria-hidden="true" />
            <span>本月任务</span>
            <span v-if="overview && taskDelta" class="cut-delta" :class="{ 'is-down': taskDelta.down, 'is-flat': taskDelta.flat }">
              {{ taskDelta.text }}
            </span>
          </div>
          <Skeleton v-if="(overviewLoading || overviewPreparing) && !overview" class="h-9 w-24" />
          <div v-else class="cut-kpi-row">
            <strong class="cut-val" :class="{ 'is-muted': !overview || total.task_count === 0 }">
              {{ overview ? total.task_count.toLocaleString('zh-CN') : '—' }}
            </strong>
            <span v-if="overview" class="cut-unit">项</span>
          </div>
          <div class="cut-spark-bars is-slate" aria-hidden="true">
            <i
              v-for="bar in taskSpark"
              :key="bar.key"
              :title="bar.title"
              :class="{ 'is-last': bar.last, 'is-muted': bar.muted }"
              :style="{ height: `${bar.height}%` }"
            />
          </div>
        </div>

        <div class="cut-kpi-col">
          <div class="cut-kpi-lbl">
            <i class="cut-sw is-sky" aria-hidden="true" />
            <span>设备工时</span>
            <span v-if="overview && timeDelta" class="cut-delta" :class="{ 'is-down': timeDelta.down, 'is-flat': timeDelta.flat }">
              {{ timeDelta.text }}
            </span>
          </div>
          <Skeleton v-if="(overviewLoading || overviewPreparing) && !overview" class="h-9 w-32" />
          <div v-else class="cut-kpi-row">
            <strong v-if="workHours !== null && workMinutes !== null" class="cut-val" :class="{ 'is-muted': workHours === 0 && workMinutes === '00' }">
              {{ workHours }}<span class="cut-unit-sm">时</span>{{ workMinutes }}<span class="cut-unit-sm">分</span>
            </strong>
            <strong v-else class="cut-val is-muted">—</strong>
          </div>
          <svg class="cut-spark-svg" viewBox="0 0 180 26" preserveAspectRatio="none" aria-hidden="true">
            <defs>
              <linearGradient id="cut-hr-spark" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="currentColor" stop-opacity="0.18" />
                <stop offset="100%" stop-color="currentColor" stop-opacity="0" />
              </linearGradient>
            </defs>
            <template v-if="hoursSpark">
              <path v-if="hoursSpark.area" :d="hoursSpark.area" fill="url(#cut-hr-spark)" />
              <path :d="hoursSpark.line" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" />
              <circle :cx="hoursSpark.last.x" :cy="hoursSpark.last.y" r="2.7" class="cut-spark-dot" vector-effect="non-scaling-stroke" />
            </template>
            <line v-else x1="0" y1="22" x2="180" y2="22" class="cut-spark-flat" vector-effect="non-scaling-stroke" />
          </svg>
        </div>
      </article>

      <!-- 右侧：本月能耗独立卡 -->
      <article class="cut-energy-card" aria-label="本月能耗">
        <div class="cut-energy-head">
          <span>本月能耗</span>
          <span>当月累计</span>
        </div>

        <div v-if="energy && !energyConnected" class="cut-energy-empty">
          <PlugZap :size="18" aria-hidden="true" />
          <span>能耗数据源暂未接入</span>
        </div>

        <div v-else class="cut-energy-list">
          <div class="cut-energy-row" aria-label="电耗">
            <span class="cut-energy-meta">
              <span class="cut-energy-icon is-elec" aria-hidden="true"><Zap :size="13" /></span>
              <span>电耗</span>
            </span>
            <Skeleton v-if="energyLoading && !energy" class="h-6 w-20" />
            <span v-else-if="electricity != null" class="cut-energy-val">
              {{ electricity.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }}
              <span class="cut-unit">{{ energy?.units?.electricity || 'kWh' }}</span>
            </span>
            <span v-else class="cut-energy-state" :class="{ 'is-err': moduleErrors.energy && !energy }">
              {{ moduleErrors.energy && !energy ? '读取失败' : '暂无数据' }}
            </span>
          </div>

          <div class="cut-energy-row" aria-label="气耗">
            <span class="cut-energy-meta">
              <span class="cut-energy-icon is-gas" aria-hidden="true"><Wind :size="13" /></span>
              <span>气耗</span>
            </span>
            <Skeleton v-if="energyLoading && !energy" class="h-6 w-20" />
            <span v-else-if="gas != null" class="cut-energy-val">
              {{ gas.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }}
              <span class="cut-unit">{{ energy?.units?.gas || 'Nm³' }}</span>
            </span>
            <span v-else class="cut-energy-state" :class="{ 'is-err': moduleErrors.energy && !energy }">
              {{ moduleErrors.energy && !energy ? '读取失败' : '暂无数据' }}
            </span>
          </div>
        </div>
      </article>
    </section>

    <!-- 核心看板 2:1 -->
    <section class="cut-board" aria-label="生产看板">
      <article class="cut-card" aria-labelledby="cut-trend-title">
        <header class="cut-card__head">
          <div class="cut-card__title">
            <h2 id="cut-trend-title">生产趋势</h2>
            <span class="cut-card__count">近 7 天</span>
            <div class="cut-legend" aria-hidden="true">
              <span><i class="cut-lg-box" />切割长度 (m)</span>
              <span><i class="cut-lg-line" />设备工时 (h)</span>
            </div>
          </div>
          <RouterLink v-if="can('leadership-report')" to="/admin/reports/leadership" class="cut-head-link">
            <span>领导报表</span>
            <ArrowUpRight :size="13" aria-hidden="true" />
          </RouterLink>
        </header>

        <div v-if="(overviewLoading || overviewPreparing) && !overview" class="cut-chart-state" role="status">
          <Spinner />
          <span>{{ overviewPreparing ? '正在准备生产统计…' : '正在读取生产数据…' }}</span>
        </div>
        <div v-else-if="!overview || !dailyRecords.length" class="cut-chart-state">
          {{ moduleErrors.production && !overview ? '生产统计读取失败' : '暂无趋势数据' }}
        </div>
        <div v-else ref="trendElement" class="cut-chart" role="img" aria-label="近七天切割长度与设备工时趋势图" />
      </article>

      <article class="cut-card" aria-labelledby="cut-cal-title">
        <header class="cut-card__head">
          <div class="cut-card__title">
            <h2 id="cut-cal-title">本月活跃日历</h2>
          </div>
          <RouterLink v-if="can('workshop-report')" to="/admin/reports/workshop" class="cut-head-link">
            <span>车间报表</span>
            <ArrowUpRight :size="13" aria-hidden="true" />
          </RouterLink>
        </header>

        <div v-if="(overviewLoading || overviewPreparing) && !overview" class="cut-chart-state" role="status">
          <Spinner />
        </div>
        <div v-else-if="!overview" class="cut-chart-state">
          {{ moduleErrors.production ? '生产状态读取失败' : '暂无生产状态' }}
        </div>
        <div v-else class="cut-cal">
          <div class="cut-cal__stat">
            <strong>{{ activeDays }}<span>/ {{ elapsedDays }} 天</span></strong>
            <span class="cut-cal__pct">{{ activeRatio }}%</span>
          </div>

          <div>
            <div class="cut-cal__weekdays" aria-hidden="true">
              <span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span>
            </div>
            <TooltipProvider :delay-duration="100">
              <div class="cut-cal__grid" role="group" :aria-label="`本月有生产记录 ${activeDays} 天，无记录 ${idleDays} 天`">
                <template v-for="cell in calendarDays" :key="cell.key">
                  <span v-if="cell.day === null" class="cut-cal__day is-blank" aria-hidden="true" />
                  <span v-else-if="cell.future" class="cut-cal__day is-future">{{ cell.day }}</span>
                  <Tooltip v-else>
                    <TooltipTrigger as-child>
                      <span
                        class="cut-cal__day"
                        :class="[{ 'is-today': cell.today }, `is-lv-${cell.level}`]"
                        tabindex="0"
                        :aria-label="cell.dateLabel"
                      >{{ cell.day }}</span>
                    </TooltipTrigger>
                    <TooltipContent class="border border-gray-200 bg-white text-center text-black tabular-nums shadow-md [&_svg]:bg-white [&_svg]:fill-white" :side-offset="7">
                      <div class="font-semibold">{{ cell.dateLabel }}</div>
                      <div>{{ cell.details }}</div>
                    </TooltipContent>
                  </Tooltip>
                </template>
              </div>
            </TooltipProvider>
          </div>

          <div class="cut-cal__foot">
            <span>有生产 {{ activeDays }} 天 · 无记录 {{ idleDays }} 天</span>
            <span class="cut-cal__scale" aria-hidden="true">
              <span>少</span>
              <i class="s0" />
              <i class="s1" />
              <i class="s2" />
              <i class="s3" />
              <i class="s4" />
              <span>多</span>
            </span>
          </div>
        </div>
      </article>
    </section>

    <!-- 底部：最近告警（扁平发丝线列表 + 内嵌圆角严重度竖条） -->
    <section class="cut-card" aria-labelledby="cut-alarm-title">
      <header class="cut-card__head">
        <div class="cut-card__title">
          <h2 id="cut-alarm-title">最近告警</h2>
          <span v-if="openAlarmCount" class="cut-open-badge">{{ openAlarmCount }} 未解除</span>
        </div>
        <RouterLink v-if="can('alarm-center')" to="/admin/alarms" class="cut-head-link">
          <span>查看全部</span>
          <ArrowUpRight :size="13" aria-hidden="true" />
        </RouterLink>
      </header>

      <div v-if="alarmLoading && !alarmStatus" class="cut-alarm-empty" role="status">
        <Spinner />
      </div>
      <div v-else-if="!incidents.length" class="cut-alarm-empty">
        {{ moduleErrors.alarms && !alarmStatus ? '告警读取失败' : alarmStatus?.enabled ? '当前暂无告警' : '告警监控未启用' }}
      </div>
      <div v-else class="cut-alarm-list">
        <component
          :is="can('alarm-center') ? RouterLink : 'div'"
          v-for="item in incidents.slice(0, 4)"
          :key="item.incident_id"
          :to="can('alarm-center') ? '/admin/alarms' : undefined"
          class="cut-alarm-row"
        >
          <span class="cut-sev-bar" :class="sevClass(item.severity)" aria-hidden="true" />
          <div class="cut-alarm-main">
            <span class="cut-alarm-title">{{ item.alarm_desc || item.alarm_code || '设备告警' }}</span>
            <span class="cut-alarm-meta">
              {{ severityText[item.severity] || '告警' }} · {{ formatDeviceDisplay(item.machine_no) || currentLineName }} · {{ item.alarm_class || '运行监控' }}
            </span>
          </div>
          <span :class="item.status === 'open' ? 'cut-pill-open' : 'cut-pill-closed'">
            {{ item.status === 'open' ? '未解除' : '已解除' }}
          </span>
          <time class="cut-alarm-time">{{ formatChineseDateTime(item.last_seen_at) }}</time>
        </component>
      </div>
    </section>
  </div>
</template>

<style scoped>
.cut-home {
  --c-teal: light-dark(#0d9488, #2dd4bf);
  --c-teal-text: light-dark(#0f766e, #5eead4);
  --c-teal-soft: light-dark(rgb(13 148 136 / 0.1), rgb(45 212 191 / 0.14));
  --c-sky: light-dark(#0ea5e9, #38bdf8);
  --c-sky-text: light-dark(#0369a1, #7dd3fc);
  --c-sky-soft: light-dark(rgb(14 165 233 / 0.11), rgb(56 189 248 / 0.15));
  --c-warn: light-dark(#d97706, #f5b041);
  --c-warn-text: light-dark(#b45309, #fbbf24);
  --c-warn-soft: light-dark(rgb(217 119 6 / 0.1), rgb(245 176 65 / 0.13));
  --c-err: light-dark(#e11d48, #fb7185);
  --c-err-text: light-dark(#be123c, #fda4af);
  --c-err-soft: light-dark(rgb(225 29 72 / 0.09), rgb(251 113 133 / 0.14));
  --c-slot: light-dark(#f3f4f6, rgb(255 255 255 / 0.065));
  --c-hover: light-dark(rgb(15 23 42 / 0.03), rgb(255 255 255 / 0.04));
  --c-muted-4: light-dark(#9ca3af, #5a5a64);

  --cal-0: light-dark(#f1f3f5, rgb(255 255 255 / 0.055));
  --cal-1: light-dark(#ccfbf1, rgb(45 212 191 / 0.18));
  --cal-2: light-dark(#5eead4, rgb(45 212 191 / 0.36));
  --cal-3: light-dark(#14b8a6, rgb(45 212 191 / 0.64));
  --cal-4: light-dark(#0f766e, #2dd4bf);
  --cal-fg-1: light-dark(#0f766e, #99f6e4);
  --cal-fg-2: light-dark(#064e3b, #e6fffa);
  --cal-fg-3: light-dark(#ffffff, #042f2e);
  --cal-fg-4: light-dark(#ffffff, #042f2e);

  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  width: 100%;
  padding-bottom: 24px;
  font-variant-numeric: tabular-nums;
}

/* 开放式页头 */
.cut-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
}

.cut-head__left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.cut-head h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.025em;
  color: var(--foreground);
}

.cut-line-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 23px;
  padding: 0 9px;
  border-radius: 999px;
  background: var(--c-slot);
  font-size: 11.5px;
  font-weight: 500;
  color: var(--muted-foreground);
}

.cut-line-pill i {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--c-teal);
}

.cut-status-chip {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: var(--c-warn-soft);
  color: var(--c-warn-text);
  font-size: 11px;
  font-weight: 560;
}

.cut-head__right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.cut-updated {
  font-size: 12px;
  color: var(--muted-foreground);
}

.cut-refresh-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--card);
  color: var(--foreground);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  height: 28px;
  padding: 0 11px;
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  transition: background 0.12s, border-color 0.12s;
}

.cut-refresh-btn:hover:not(:disabled) {
  background: var(--c-hover);
}

.cut-refresh-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* 3:1 Bento 核心指标区 */
.cut-bento {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(280px, 22.5cqi, 412px);
  gap: clamp(12px, 1.1cqi, 18px);
}

.cut-prod-card {
  background-color: var(--card);
  background-image: linear-gradient(
    135deg,
    light-dark(rgb(13 148 136 / 0.045), rgb(45 212 191 / 0.06)) 0%,
    transparent 58%
  );
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: 14px;
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  padding: clamp(18px, 1.45cqi, 26px) clamp(20px, 1.6cqi, 30px);
  display: grid;
  grid-template-columns: minmax(0, 1.28fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: clamp(18px, 1.4cqi, 26px);
}

.cut-kpi-col {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: clamp(14px, 1.15cqi, 20px);
  min-width: 0;
}

.cut-kpi-col + .cut-kpi-col {
  padding-left: clamp(18px, 1.4cqi, 26px);
  border-left: 1px solid var(--border);
}

.cut-kpi-lbl {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: clamp(12px, 0.82cqi, 14px);
  font-weight: 500;
  color: var(--muted-foreground);
}

.cut-sw {
  width: 7px;
  height: 7px;
  border-radius: 2px;
  flex-shrink: 0;
}

.cut-sw.is-teal { background: var(--c-teal); }
.cut-sw.is-sky { background: var(--c-sky); }
.cut-sw.is-slate { background: var(--muted-foreground); border-radius: 999px; }

.cut-delta {
  margin-left: auto;
  height: 19px;
  padding: 0 6.5px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 600;
  background: var(--c-teal-soft);
  color: var(--c-teal-text);
  white-space: nowrap;
}

.cut-delta.is-down {
  background: var(--c-err-soft);
  color: var(--c-err-text);
}

.cut-delta.is-flat {
  background: var(--c-slot);
  color: var(--muted-foreground);
}

.cut-kpi-row {
  min-height: clamp(36px, 2.5cqi, 46px);
  display: flex;
  align-items: baseline;
  gap: 5px;
  white-space: nowrap;
  overflow: hidden;
}

.cut-hero-val {
  font-size: clamp(30px, 2.35cqi, 42px);
  font-weight: 660;
  letter-spacing: -0.035em;
  line-height: 1;
  color: var(--foreground);
}

.cut-val {
  font-size: clamp(25px, 2cqi, 36px);
  font-weight: 640;
  letter-spacing: -0.025em;
  line-height: 1;
  color: var(--foreground);
}

.cut-hero-val.is-muted,
.cut-val.is-muted {
  color: var(--muted-foreground);
  font-weight: 500;
}

.cut-unit {
  font-size: clamp(12px, 0.85cqi, 14.5px);
  font-weight: 450;
  color: var(--muted-foreground);
}

.cut-unit-sm {
  font-size: clamp(12px, 0.85cqi, 14.5px);
  font-weight: 450;
  color: var(--muted-foreground);
  margin: 0 2px 0 2px;
}

.cut-spark-bars {
  display: flex;
  align-items: flex-end;
  gap: clamp(5px, 0.42cqi, 8px);
  height: clamp(26px, 2.35cqi, 42px);
  border-bottom: 1px solid var(--border);
  padding-bottom: 1px;
}

.cut-spark-bars i {
  flex: 1;
  border-radius: 3px 3px 0 0;
  background: var(--c-teal);
  opacity: 0.24;
  transition: opacity 0.12s;
}

.cut-spark-bars i:hover { opacity: 0.72; }
.cut-spark-bars i.is-last { opacity: 0.92; }
.cut-spark-bars i.is-muted { opacity: 0.12; }
.cut-spark-bars.is-slate i { background: var(--muted-foreground); opacity: 0.24; }
.cut-spark-bars.is-slate i.is-last { opacity: 0.78; }

.cut-spark-svg {
  width: 100%;
  height: clamp(26px, 2.35cqi, 42px);
  display: block;
  overflow: visible;
  color: var(--c-sky);
}

.cut-spark-dot {
  fill: var(--card);
  stroke: var(--c-sky);
  stroke-width: 1.6;
}

.cut-spark-flat {
  stroke: var(--border);
  stroke-width: 1.5;
}

/* 本月能耗独立卡 */
.cut-energy-card {
  background: light-dark(#fafbfc, #1f1f23);
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: 14px;
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  padding: clamp(16px, 1.35cqi, 24px) clamp(18px, 1.5cqi, 26px);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  min-width: 0;
}

.cut-energy-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: clamp(12px, 0.8cqi, 13.5px);
  font-weight: 500;
  color: var(--muted-foreground);
  padding-bottom: 6px;
}

.cut-energy-list {
  display: flex;
  flex-direction: column;
}

.cut-energy-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: clamp(10px, 0.85cqi, 15px) 0;
}

.cut-energy-row:last-child { padding-bottom: 2px; }
.cut-energy-row + .cut-energy-row { border-top: 1px solid var(--border); }

.cut-energy-meta {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  font-size: clamp(12.5px, 0.84cqi, 14px);
  font-weight: 500;
  color: var(--foreground);
}

.cut-energy-icon {
  width: 26px;
  height: 26px;
  border-radius: 7px;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.cut-energy-icon.is-elec { background: var(--c-warn-soft); color: var(--c-warn-text); }
.cut-energy-icon.is-gas { background: var(--c-sky-soft); color: var(--c-sky-text); }

.cut-energy-val {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  font-size: clamp(19px, 1.45cqi, 26px);
  font-weight: 630;
  letter-spacing: -0.025em;
  color: var(--foreground);
  white-space: nowrap;
}

.cut-energy-state {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted-foreground);
}

.cut-energy-state.is-err { color: var(--c-err-text); }

.cut-energy-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 14px 0;
  font-size: 12.5px;
  color: var(--muted-foreground);
}

/* 核心看板：左趋势图 + 右方格活跃日历 */
.cut-board {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(316px, 22.5cqi, 412px);
  gap: clamp(12px, 1.1cqi, 18px);
  align-items: stretch;
}

.cut-card {
  background: var(--card);
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: 14px;
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(15 23 42 / 0.025));
  overflow: hidden;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.cut-card__head {
  padding: clamp(13px, 1cqi, 17px) clamp(18px, 1.4cqi, 24px);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.cut-card__title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 12px;
}

.cut-card__head h2 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--foreground);
}

.cut-card__count {
  font-size: 12px;
  color: var(--muted-foreground);
}

.cut-legend {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  font-size: 11.5px;
  color: var(--muted-foreground);
}

.cut-legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.cut-lg-box {
  width: 7px;
  height: 7px;
  border-radius: 2px;
  background: var(--c-teal);
  opacity: 0.78;
}

.cut-lg-line {
  width: 12px;
  height: 2px;
  border-radius: 999px;
  background: var(--c-sky);
}

.cut-head-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 6px;
  border-radius: 5px;
  font-size: 12px;
  color: var(--muted-foreground);
  text-decoration: none;
  white-space: nowrap;
  transition: background 0.12s, color 0.12s;
}

.cut-head-link:hover {
  background: var(--c-hover);
  color: var(--foreground);
}

.cut-chart {
  flex: 1;
  min-height: clamp(268px, 20cqi, 360px);
  padding: 8px 10px 6px;
}

.cut-chart-state {
  flex: 1;
  min-height: 240px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 13px;
  color: var(--muted-foreground);
}

/* 本月活跃日历 */
.cut-cal {
  padding: clamp(15px, 1.25cqi, 22px) clamp(18px, 1.45cqi, 24px) clamp(14px, 1.15cqi, 20px);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: clamp(12px, 1cqi, 18px);
  flex: 1;
}

.cut-cal__stat {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.cut-cal__stat strong {
  font-size: clamp(23px, 1.7cqi, 30px);
  font-weight: 650;
  letter-spacing: -0.025em;
  color: var(--foreground);
}

.cut-cal__stat strong span {
  font-size: 13px;
  font-weight: 450;
  color: var(--muted-foreground);
  margin-left: 4px;
}

.cut-cal__pct {
  height: 21px;
  padding: 0 8px;
  border-radius: 999px;
  background: var(--c-teal-soft);
  color: var(--c-teal-text);
  font-size: 11.5px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
}

.cut-cal__weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: clamp(5px, 0.45cqi, 8px);
  margin-bottom: 6px;
  text-align: center;
  font-size: clamp(10.5px, 0.72cqi, 12px);
  font-weight: 500;
  color: var(--muted-foreground);
}

.cut-cal__weekdays span:nth-child(n + 6) {
  color: var(--c-muted-4);
}

.cut-cal__grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: clamp(5px, 0.45cqi, 8px);
}

.cut-cal__day {
  aspect-ratio: 1;
  border-radius: clamp(6px, 0.45cqi, 8px);
  display: grid;
  place-items: center;
  font-size: clamp(11px, 0.8cqi, 13px);
  font-weight: 500;
  color: var(--muted-foreground);
  background: var(--cal-0);
  transition: transform 0.1s ease;
}

.cut-cal__day.is-blank { background: transparent; }
.cut-cal__day.is-lv-1 { background: var(--cal-1); color: var(--cal-fg-1); }
.cut-cal__day.is-lv-2 { background: var(--cal-2); color: var(--cal-fg-2); font-weight: 550; }
.cut-cal__day.is-lv-3 { background: var(--cal-3); color: var(--cal-fg-3); font-weight: 560; }
.cut-cal__day.is-lv-4 { background: var(--cal-4); color: var(--cal-fg-4); font-weight: 600; }
.cut-cal__day.is-future {
  background: transparent;
  border: 1px dashed var(--border);
  color: var(--c-muted-4);
}
.cut-cal__day.is-today {
  outline: 1.5px solid var(--foreground);
  outline-offset: 1px;
}
.cut-cal__day:not(.is-blank):not(.is-future):hover {
  transform: scale(1.06);
}

.cut-cal__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--muted-foreground);
  padding-top: 2px;
}

.cut-cal__scale {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 10.5px;
}

.cut-cal__scale i {
  width: 9px;
  height: 9px;
  border-radius: 2.5px;
  display: inline-block;
}
.cut-cal__scale .s0 { background: var(--cal-0); }
.cut-cal__scale .s1 { background: var(--cal-1); }
.cut-cal__scale .s2 { background: var(--cal-2); }
.cut-cal__scale .s3 { background: var(--cal-3); }
.cut-cal__scale .s4 { background: var(--cal-4); }

/* 最近告警列表 */
.cut-open-badge {
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--c-err-soft);
  color: var(--c-err-text);
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
}

.cut-alarm-empty {
  min-height: 88px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: var(--muted-foreground);
}

.cut-alarm-row {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: clamp(12px, 0.95cqi, 16px) clamp(18px, 1.4cqi, 24px);
  text-decoration: none;
  color: inherit;
  transition: background 0.1s ease;
}

.cut-alarm-row + .cut-alarm-row { border-top: 1px solid var(--border); }
.cut-alarm-row:hover { background: var(--c-hover); }

.cut-sev-bar {
  width: 3px;
  height: clamp(26px, 2cqi, 34px);
  border-radius: 999px;
  flex-shrink: 0;
  background: var(--c-muted-4);
  opacity: 0.55;
}

.cut-sev-bar.is-high { background: var(--c-err); opacity: 1; }
.cut-sev-bar.is-mid { background: var(--c-warn); opacity: 1; }

.cut-alarm-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.cut-alarm-title {
  font-size: clamp(13px, 0.88cqi, 14.5px);
  font-weight: 560;
  color: var(--foreground);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cut-alarm-meta {
  font-size: 11.5px;
  color: var(--muted-foreground);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cut-pill-open {
  height: 21px;
  padding: 0 8px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: var(--c-err-soft);
  color: var(--c-err-text);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.cut-pill-open::before {
  content: "";
  width: 5.5px;
  height: 5.5px;
  border-radius: 999px;
  background: var(--c-err);
}

.cut-pill-closed {
  height: 21px;
  padding: 0 8px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  background: var(--c-slot);
  color: var(--muted-foreground);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.cut-alarm-time {
  font-size: 12px;
  color: var(--muted-foreground);
  white-space: nowrap;
}

@media (max-width: 1080px) {
  .cut-bento,
  .cut-board {
    grid-template-columns: 1fr;
  }

  .cut-prod-card {
    grid-template-columns: 1fr;
  }

  .cut-kpi-col + .cut-kpi-col {
    padding-left: 0;
    padding-top: 12px;
    border-left: 0;
    border-top: 1px solid var(--border);
  }
}
</style>
