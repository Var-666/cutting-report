<script setup lang="ts">
import { chartLabelSize } from '../theme/reportVariables'
import { reportAsyncError } from '../api/browserObservations.ts'

import type { LeadershipReport, ReportJob } from '../types/reports'
import type { EnergyMonthReport } from '../types/energy'
import type { AlarmIncident, AlarmStatus } from '../types/alarms'

import type { EChartsType as ECharts } from 'echarts/core'
import type { EChartsOption } from 'echarts'
import type { Ref } from 'vue'
import type { ReportReadMode } from '../api/reportRequests'

import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { NAlert, NButton, NCard, NEmpty, NNumberAnimation, NSkeleton, NSpin, NStatistic, NTag, NText, useThemeVars } from 'naive-ui'
import { getAlarmStatus, listAlarmIncidents } from '../api/alarms.ts'
import { getEnergyMonth } from '../api/energy.ts'
import { getLeadershipReport, listReports } from '../api/cutting.ts'
import { cuttingOverviewFreshness } from '../api/productionOverview.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_POLL_LIMIT, reportIsRefreshing, waitForReportPoll } from '../api/reportRequests'
import AppIcon from '../components/AppIcon.vue'
import HomeKpiCard from '../components/HomeKpiCard.vue'
import HomeSectionHeader from '../components/HomeSectionHeader.vue'
import { formatChineseDate, formatChineseDateTime, formatChineseMonth } from '../utils/dateDisplay.ts'
import { formatDeviceDisplay } from '../utils/deviceDisplay.ts'
import { useAppStore } from '../state/app.ts'
import { deviceSelection } from '../state/devices.ts'

use([BarChart, LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const app = useAppStore()
const theme = useThemeVars()
const reportDate = ref(reportToday())
const reportMonth = computed(() => reportDate.value.slice(0, 7))
const overviewLoading = ref(true)
const historyLoading = ref(true)
const energyLoading = ref(true)
const alarmLoading = ref(true)
const overview = ref<LeadershipReport | null>(null)
const energy = ref<EnergyMonthReport | null>(null)
const alarmStatus = ref<AlarmStatus | null>(null)
const incidents = ref<AlarmIncident[]>([])
const recentReports = ref<ReportJob[]>([])
const historyTotal = ref(0)
const moduleLabels = { production: '生产统计', energy: '能耗', alarms: '最近告警', history: '最近生成报告' }
type Module = keyof typeof moduleLabels
const moduleErrors = ref<Partial<Record<Module, string>>>({})
const error = computed(() => (Object.keys(moduleErrors.value) as Module[]).map(key => moduleLabels[key]).join('、'))
const overviewPreparing = ref(false)
const overviewFreshness = ref(cuttingOverviewFreshness(null))
const requests = new Map<Module, AbortController>()
const trendElement = ref<HTMLElement | null>(null)
const statusElement = ref<HTMLElement | null>(null)
let trendChart: ECharts | null = null
let statusChart: ECharts | null = null

const total = computed(() => overview.value?.current_month_total || { task_count: 0, cut_length_m: 0, work_time_seconds: 0 })
const previousTotal = computed<Partial<LeadershipReport['current_month_total']>>(() => overview.value?.comparison_total || {})
const dailyRecords = computed(() => [...(overview.value?.daily_records || [])].sort((left, right) => left.period_start.localeCompare(right.period_start)))
const activeDays = computed(() => dailyRecords.value.filter((item) => Number(item.task_count) > 0).length)
const elapsedDays = computed(() => Math.max(activeDays.value, Number(energy.value?.elapsed_day_count || reportDate.value.slice(8))))
const energySummary = computed<Partial<EnergyMonthReport['summary']>>(() => energy.value?.summary || {})
const energyConnected = computed(() => energy.value?.energy_connected !== false)
const electricity = computed(() => energySummary.value.electricity?.value)
const gas = computed(() => energySummary.value.gas?.value)
const metricSeries = computed(() => ({
  tasks: dailyRecords.value.map((item) => item.task_count),
  length: dailyRecords.value.map((item) => item.cut_length_m),
  hours: dailyRecords.value.map((item) => Number.isFinite(item.work_time_seconds) ? item.work_time_seconds / 3600 : null),
}))

const quickLinks = [
  { to: '/admin/reports/leadership', title: '领导报表', icon: 'briefcase' },
  { to: '/admin/reports/workshop', title: '车间报表', icon: 'factory' },
  { to: '/admin/reports/equipment', title: '设备报表', icon: 'chart' },
]
const reportTypeText = { leadership: '领导报表', workshop: '车间报表', equipment: '设备报表', custom: '自定义报表', welding: '生产统计报表' }
const statusText = { pending: '等待中', querying: '查询中', calculating: '统计中', analyzing: '分析中', rendering: '渲染中', completed: '已完成', failed: '失败' }
const severityText: Record<string, string> = { critical: '严重', high: '高', medium: '一般', low: '提示' }

const workSeconds = computed(() => overview.value && Number.isFinite(total.value.work_time_seconds)
  ? Math.max(0, Math.round(total.value.work_time_seconds)) : null)
const workHours = computed(() => workSeconds.value == null ? null : Math.floor(workSeconds.value / 3600))
const workUnit = computed(() => workSeconds.value == null ? '' : `小时 ${String(Math.floor((workSeconds.value % 3600) / 60)).padStart(2, '0')}分`)

function comparisonStatus(current: unknown, previous: unknown) {
  if ([current, previous].some((value) => value == null || value === '' || !Number.isFinite(Number(value))) || Number(previous) <= 0) return { text: '暂无上月对比', direction: 'flat' }
  const change = (Number(current) - Number(previous)) / Number(previous) * 100
  if (change === 0) return { text: '与上月持平', direction: 'flat' }
  const direction = change > 0 ? 'up' : 'down'
  const percent = Math.abs(change) < 0.1 ? '<0.1' : Number(Math.abs(change).toFixed(1))
  return { text: `${direction === 'up' ? '↑' : '↓'} ${percent}% 较上月`, direction }
}

const taskComparison = computed(() => comparisonStatus(total.value.task_count, previousTotal.value.task_count))
const lengthComparison = computed(() => comparisonStatus(total.value.cut_length_m, previousTotal.value.cut_length_m))
const timeComparison = computed(() => comparisonStatus(total.value.work_time_seconds, previousTotal.value.work_time_seconds))
const overviewStatus = computed(() => !overview.value ? '' : moduleErrors.value.production ? '刷新失败'
  : overviewLoading.value || overviewFreshness.value.refreshing ? '正在更新' : overview.value.source_mode === 'demo' ? '演示数据'
  : overviewFreshness.value.stale ? '历史结果' : total.value.task_count === 0 ? '本月无生产记录' : '')

function reportPeriod(item: ReportJob | null) {
  if (!item?.report_date) return '--'
  return item.report_type === 'leadership' ? formatChineseMonth(item.report_date) : formatChineseDate(item.report_date)
}

function resizeCharts() { trendChart?.resize(); statusChart?.resize() }
const chartResizeObserver = new ResizeObserver(resizeCharts)
watch([trendElement, statusElement], (elements) => {
  chartResizeObserver.disconnect()
  elements.filter((element): element is HTMLElement => Boolean(element)).forEach((element) => chartResizeObserver.observe(element))
}, { flush: 'post' })

function renderCharts() {
  if (trendElement.value && overview.value) {
    trendChart ||= init(trendElement.value)
    const rows = dailyRecords.value.slice(-7)
    trendChart.setOption<EChartsOption>({
      animationDuration: app.reducedMotion ? 0 : 300,
      textStyle: { fontFamily: theme.value.fontFamily },
      color: [theme.value.primaryColor, theme.value.successColor],
      tooltip: { trigger: 'axis', borderWidth: 0, backgroundColor: theme.value.popoverColor, textStyle: { color: theme.value.textColor1, fontSize: chartLabelSize } },
      legend: { top: 4, right: 8, itemWidth: 11, itemHeight: 7, textStyle: { color: theme.value.textColor3, fontSize: chartLabelSize } },
      grid: { left: 48, right: 44, top: 38, bottom: 31 },
      xAxis: { type: 'category', data: rows.map((item) => item.period_start.slice(5)), axisTick: { show: false }, axisLine: { lineStyle: { color: theme.value.borderColor } }, axisLabel: { color: theme.value.textColor3, fontSize: chartLabelSize } },
      yAxis: [{ type: 'value', splitNumber: 3, splitLine: { lineStyle: { color: theme.value.dividerColor } }, axisLabel: { color: theme.value.textColor3, fontSize: chartLabelSize } }, { type: 'value', splitNumber: 3, splitLine: { show: false }, axisLabel: { show: false } }],
      series: [
        { name: '切割长度（米）', type: 'bar', barMaxWidth: 28, data: rows.map(item => Number.isFinite(item.cut_length_m) ? item.cut_length_m.toFixed(1) : null), itemStyle: { borderRadius: [2, 2, 0, 0] } },
        { name: '设备工时（小时）', type: 'line', yAxisIndex: 1, smooth: true, symbolSize: 6, data: rows.map(item => Number.isFinite(item.work_time_seconds) ? (item.work_time_seconds / 3600).toFixed(1) : null), lineStyle: { width: 2 }, areaStyle: { opacity: .06 } },
      ],
    }, true)
  } else if (trendChart) { trendChart.dispose(); trendChart = null }
  if (statusElement.value && overview.value) {
    statusChart ||= init(statusElement.value)
    const active = activeDays.value
    const idle = Math.max(0, elapsedDays.value - active)
    statusChart.setOption<EChartsOption>({
      animationDuration: app.reducedMotion ? 0 : 300,
      textStyle: { fontFamily: theme.value.fontFamily },
      color: [theme.value.successColor, theme.value.dividerColor],
      tooltip: { backgroundColor: theme.value.popoverColor, borderColor: theme.value.borderColor, textStyle: { color: theme.value.textColor1 }, trigger: 'item', formatter: '{b}：{c} 天' },
      series: [{ type: 'pie', radius: ['61%', '79%'], center: ['50%', '50%'], label: { show: false }, emphasis: { scaleSize: 3 }, data: [{ name: '生产日', value: active }, { name: '无生产记录', value: idle || 0.001 }] }],
    }, true)
  } else if (statusChart) { statusChart.dispose(); statusChart = null }
}

async function readModule<T>(key: Module, loading: Ref<boolean>, mode: ReportReadMode,
  read: (signal: AbortSignal, mode: ReportReadMode, preparing: () => void) => Promise<T>, apply: (data: T) => boolean | void) {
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

async function loadDashboard(retry = false) {
  const previousMonth = reportMonth.value
  reportDate.value = reportToday()
  const month = reportMonth.value
  const monthChanged = month !== previousMonth
  if (monthChanged) { overview.value = null; energy.value = null; overviewFreshness.value = cuttingOverviewFreshness(null) }
  const shouldRead = (key: Module, loading: Ref<boolean>) => !retry || Boolean(moduleErrors.value[key] && !loading.value)
  const mode = retry && !monthChanged ? 'refresh' : 'read'
  const pending: Promise<void>[] = []
  if (monthChanged || shouldRead('production', overviewLoading)) pending.push(readModule('production', overviewLoading, mode,
    (signal, readMode, onPreparing) => getLeadershipReport(month, { signal, mode: readMode, onPreparing }),
    data => {
      overviewFreshness.value = cuttingOverviewFreshness(data)
      const state = overviewFreshness.value
      overviewPreparing.value = state.preparing && state.refreshing
      if (!state.preparing) overview.value = data
      if (!state.refreshing && (state.refreshFailed || state.preparing)) throw new Error('生产统计未更新')
      return state.refreshing
    }))
  if (monthChanged || shouldRead('energy', energyLoading)) pending.push(readModule('energy', energyLoading, mode,
    (signal, readMode) => getEnergyMonth(month, { signal, mode: readMode }),
    data => {
      energy.value = data
      if (data.meta?.report_data.refresh_failed && !reportIsRefreshing(data)) throw new Error('能耗未更新')
      return reportIsRefreshing(data)
    }))
  if (shouldRead('history', historyLoading)) pending.push(readModule('history', historyLoading, 'read',
    signal => listReports({ page: 1, pageSize: 10, signal, force: retry }),
    data => { recentReports.value = data.items.slice(0, 3); historyTotal.value = data.total }))
  if (shouldRead('alarms', alarmLoading)) pending.push(readModule('alarms', alarmLoading, 'read',
    signal => Promise.all([getAlarmStatus({ signal }), listAlarmIncidents({ limit: 4 }, { signal })]),
    ([status, rows]) => { alarmStatus.value = status; incidents.value = rows }))
  await Promise.all(pending)
}

watch([theme, () => app.reducedMotion, trendElement, statusElement, overview, energy], renderCharts, { flush: 'post' })

onMounted(() => {
  loadDashboard().catch(reportAsyncError)
})
onBeforeUnmount(() => {
  requests.forEach(controller => controller.abort())
  chartResizeObserver.disconnect()
  trendChart?.dispose()
  statusChart?.dispose()
})
</script>

<template>
  <div class="overview-page min-h-500px flex-col-stretch gap-panel overflow-hidden bg-layout lt-sm:overflow-auto">
    <header class="page-heading">
      <h1 class="page-heading__title">产线概览</h1>
      <time :datetime="reportDate">{{ formatChineseDate(reportDate) }}</time>
    </header>

    <NAlert v-if="error" title="部分概览数据读取失败" type="error" role="alert">
      <div class="flex-y-center flex-wrap gap-inset"><span>{{ error }}未能更新</span><NButton size="small" @click="loadDashboard(true)">重试失败项目</NButton></div>
    </NAlert>

    <NCard :bordered="false" class="card-wrapper bg-container" content-style="padding: 0">
      <section class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4" aria-label="本月生产概况">
        <HomeKpiCard class="border-0 border-b border-solid border-[var(--theme-divider-color)] sm:border-r xl:border-b-0" title="本月任务" :value="overview ? total.task_count : null" unit="项" :status="overviewStatus || (overview ? taskComparison.text : '')" :direction="overviewStatus ? 'flat' : taskComparison.direction" :series="metricSeries.tasks" :loading="(overviewLoading || overviewPreparing) && !overview" />
        <HomeKpiCard class="border-0 border-b border-solid border-[var(--theme-divider-color)] xl:border-r xl:border-b-0" title="切割长度" color="rgb(var(--success-color))" :value="overview ? total.cut_length_m : null" :precision="1" unit="米" :status="overview ? lengthComparison.text : ''" :direction="lengthComparison.direction" :series="metricSeries.length" :loading="(overviewLoading || overviewPreparing) && !overview" />
        <HomeKpiCard class="border-0 border-b border-solid border-[var(--theme-divider-color)] sm:border-b-0 sm:border-r" title="设备工时" color="rgb(var(--info-color))" :value="workHours" :unit="workUnit" :status="overview ? timeComparison.text : ''" :direction="timeComparison.direction" :series="metricSeries.hours" :loading="(overviewLoading || overviewPreparing) && !overview" />
        <div class="min-w-0 flex-col-stretch justify-center gap-field p-panel" aria-label="生产天数与能耗">
          <div class="flex-y-center justify-between gap-field border border-solid border-[var(--theme-divider-color)] rd-[var(--overview-tile-radius)] px-inset py-field">
            <div class="flex-col-stretch gap-tight"><NText depth="3" class="text-[length:var(--font-kpi-label)]">生产天数</NText><NSkeleton v-if="(overviewLoading || overviewPreparing) && !overview" height="24px" width="48px" /><NText v-else class="text-18px font-medium">{{ overview ? activeDays : '暂无数据' }} <NText v-if="overview" depth="3" class="text-[length:var(--font-auxiliary)]">天</NText></NText></div>
          </div>
          <div class="grid grid-cols-2 gap-field">
            <div v-for="item in [{ label: '电耗', icon: 'zap', value: electricity, unit: energy?.units?.electricity || 'kWh' }, { label: '气耗', icon: 'wind', value: gas, unit: energy?.units?.gas || 'Nm³' }]" :key="item.label" class="min-w-0 border border-dashed border-[var(--theme-divider-color)] rd-[var(--overview-tile-radius)] px-inset py-field" :aria-label="item.label">
              <div class="mb-tight flex-y-center gap-tight"><NText depth="3" class="text-[length:var(--font-kpi-label)]">{{ item.label }}</NText><AppIcon :name="item.icon" :size="14" tone="muted" /></div>
              <NSkeleton v-if="energyLoading && !energy" height="22px" width="80%" aria-label="正在获取能耗数据" role="status" />
              <NStatistic v-else tabular-nums :value="!energyConnected ? '暂未接入' : item.value == null ? moduleErrors.energy && !energy ? '读取失败' : '暂无数据' : item.value.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })" :theme-overrides="{ valueFontSize: '14px' }" class="break-words"><template #suffix><NText v-if="energyConnected && item.value != null" depth="3" class="text-[length:var(--font-auxiliary)]">{{ item.unit }}</NText></template></NStatistic>
            </div>
          </div>
        </div>
      </section>
    </NCard>

    <section class="grid grid-cols-1 gap-panel xl:grid-cols-3" aria-label="生产看板">
      <NCard :bordered="false" size="small" class="card-wrapper bg-container xl:col-span-2" aria-labelledby="trend-card-title">
        <template #header><HomeSectionHeader heading-id="trend-card-title" title="生产趋势" icon="trend" to="/admin/reports/leadership" action="近7天" /></template>
        <Transition name="fade-slide" mode="out-in">
          <div v-if="(overviewLoading || overviewPreparing) && !overview" key="loading" class="h-[var(--chart-height)] flex-center" role="status"><NSpin size="small" /><NText depth="3" class="ml-inset">{{ overviewPreparing ? '正在准备生产统计…' : '正在获取生产数据…' }}</NText></div>
          <NEmpty v-else-if="!overview || !dailyRecords.length" key="empty" class="h-[var(--chart-height)] flex-center" :description="moduleErrors.production && !overview ? '生产统计读取失败' : '暂无趋势数据'" />
          <div v-else key="chart" ref="trendElement" class="h-[var(--chart-height)] w-full" role="img" aria-label="近七天切割长度与设备工时趋势图"></div>
        </Transition>
      </NCard>
      <NCard :bordered="false" size="small" class="card-wrapper bg-container" aria-labelledby="status-card-title">
        <template #header><HomeSectionHeader heading-id="status-card-title" title="生产状态" icon="activity" to="/admin/reports/workshop" action="查看全部" /></template>
        <Transition name="fade-slide" mode="out-in">
          <div v-if="(overviewLoading || overviewPreparing) && !overview" key="loading" class="h-[var(--chart-height)] flex-center" role="status"><NSpin size="small" /></div>
          <NEmpty v-else-if="!overview" key="empty" class="h-[var(--chart-height)] flex-center" :description="moduleErrors.production ? '生产状态读取失败' : '暂无生产状态'" />
          <div v-else key="status" class="flex-col-stretch gap-inset">
            <div class="relative mx-auto h-150px w-180px">
              <div ref="statusElement" class="h-full w-full" role="img" aria-label="本月生产日状态图"></div>
              <div class="pointer-events-none absolute inset-0 flex-center flex-col" aria-hidden="true"><NNumberAnimation v-if="!app.reducedMotion" :to="activeDays" class="text-[length:var(--overview-days-size)] font-semibold" show-separator /><span v-else class="text-[length:var(--overview-days-size)] font-semibold">{{ activeDays }}</span><NText depth="3" class="text-[length:var(--font-kpi-label)]">生产天数</NText></div>
            </div>
            <div class="flex-y-center justify-between gap-field text-[length:var(--font-auxiliary)]"><span class="text-success">生产日</span><NText>{{ activeDays }} 天</NText><NText depth="3">{{ elapsedDays ? Math.round(activeDays / elapsedDays * 100) : 0 }}%</NText></div>
            <div class="flex-y-center justify-between gap-field text-[length:var(--font-auxiliary)]"><NText depth="3">无生产记录</NText><NText>{{ Math.max(0, elapsedDays - activeDays) }} 天</NText><NText depth="3">统计周期 {{ elapsedDays }} 天</NText></div>
          </div>
        </Transition>
      </NCard>
      <NCard :bordered="false" size="small" class="card-wrapper bg-container xl:max-h-[var(--overview-list-height)]" content-class="min-h-0 overflow-hidden" aria-labelledby="alarm-card-title">
        <template #header><HomeSectionHeader heading-id="alarm-card-title" title="最近告警" icon="bell" to="/admin/alarms" action="查看全部" /></template>
        <Transition name="fade" mode="out-in">
          <div v-if="alarmLoading && !alarmStatus" key="loading" class="h-full min-h-[var(--overview-loading-height)] flex-center" role="status"><NSpin size="small" /></div>
          <NEmpty v-else-if="!incidents.length" key="empty" class="h-full min-h-[var(--overview-empty-height)] flex-center" :description="moduleErrors.alarms && !alarmStatus ? '告警读取失败' : alarmStatus?.enabled ? '当前暂无告警' : '告警监控未启用'" />
          <div v-else key="alarms" class="flex-col-stretch gap-field">
            <RouterLink v-for="item in incidents.slice(0, 3)" :key="item.incident_id" to="/admin/alarms" class="h-[var(--overview-row-height)] min-w-0 flex-col-stretch gap-tight rd-[var(--card-radius)] p-tight no-underline transition-all-300 hover:bg-primary/10">
              <div class="flex-y-center justify-between gap-field"><NText class="min-w-0 flex-1 truncate">{{ item.alarm_desc || item.alarm_code || '设备告警' }}</NText><NTag size="small" :bordered="false" :type="item.status === 'open' ? 'error' : 'success'">{{ item.status === 'open' ? '未解除' : '已解除' }}</NTag></div>
              <NText depth="3" class="truncate text-[length:var(--font-auxiliary)] leading-[var(--overview-note-height)]">{{ severityText[item.severity] || '告警' }} · {{ formatDeviceDisplay(item.machine_no) || '切割设备' }} · {{ item.alarm_class || '运行监控' }}</NText>
              <NText depth="3" class="truncate text-[length:var(--font-auxiliary)] leading-[var(--overview-note-height)]">{{ formatChineseDateTime(item.last_seen_at) }}</NText>
            </RouterLink>
          </div>
        </Transition>
      </NCard>
      <NCard :bordered="false" size="small" class="card-wrapper bg-container xl:max-h-[var(--overview-list-height)]" content-class="min-h-0 overflow-hidden" aria-labelledby="reports-card-title">
        <template #header><HomeSectionHeader heading-id="reports-card-title" title="最近生成报告" icon="file" to="/admin/reports/center" :action="`查看全部${historyTotal ? ` ${historyTotal}` : ''}`" /></template>
        <Transition name="fade" mode="out-in">
          <div v-if="historyLoading && !recentReports.length" key="loading" class="h-full min-h-[var(--overview-loading-height)] flex-center" role="status"><NSpin size="small" /></div>
          <NEmpty v-else-if="!recentReports.length" key="empty" class="h-full min-h-[var(--overview-empty-height)] flex-center" :description="moduleErrors.history ? '报告列表读取失败' : '暂无已生成报告'" />
          <div v-else key="reports" class="flex-col-stretch gap-field">
            <div v-for="item in recentReports" :key="item.report_id" class="h-[var(--overview-row-height)] min-w-0 flex-y-center justify-between gap-inset">
              <div class="min-w-0 flex-1 flex-col-stretch gap-tight"><NText class="line-clamp-2 break-words leading-20px">{{ item.report_title || reportTypeText[item.report_type] || '生产报表' }}</NText><NText depth="3" class="truncate text-[length:var(--font-auxiliary)] leading-[var(--overview-note-height)]">{{ reportPeriod(item) }} · {{ item.task_count ?? '--' }} 项 · {{ formatChineseDateTime(item.generated_at || item.created_at) }}</NText></div>
              <NTag size="small" :bordered="false" :type="item.status === 'completed' ? 'success' : item.status === 'failed' ? 'error' : 'info'">{{ statusText[item.status] || item.status }}</NTag>
              <NButton v-if="item.view_url" tag="a" :href="item.view_url" target="_blank" rel="noopener" text type="primary">打开</NButton><NText v-else depth="3">—</NText>
            </div>
          </div>
        </Transition>
      </NCard>
      <NCard :bordered="false" size="small" class="card-wrapper bg-container" aria-labelledby="quick-card-title">
        <template #header><HomeSectionHeader heading-id="quick-card-title" title="快捷入口" icon="grid" /></template>
        <nav class="grid grid-cols-1 gap-panel" aria-label="核心报表快速入口">
          <RouterLink v-for="item in quickLinks" :key="item.to" :to="item.to" class="flex-y-center gap-inset rd-[var(--card-radius)] p-inset text-base-text no-underline transition-all-300 hover:bg-primary/10 focus-visible:outline-primary">
            <span class="h-36px w-36px flex-center shrink-0 rd-[var(--card-radius)] bg-primary/10 text-primary"><AppIcon :name="item.icon" :size="20" tone="current" /></span><NText class="flex-1">{{ item.title }}</NText><AppIcon name="chevron-right" :size="16" tone="current" class="text-primary" />
          </RouterLink>
        </nav>
      </NCard>
    </section>
  </div>
</template>

<style scoped>
.overview-page {
  --overview-days-size: 26px;
  --overview-tile-radius: 12px;
  --overview-list-height: 300px;
  --overview-row-height: 72px;
  --overview-loading-height: 180px;
  --overview-note-height: 16px;
  --overview-empty-height: 120px;
}
.page-heading time { color:var(--text-color-3); font-size:var(--font-auxiliary); }
</style>
