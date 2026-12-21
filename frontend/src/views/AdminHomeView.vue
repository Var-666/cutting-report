<script setup lang="ts">
import ReportHeading from '@/components/reports/ReportHeading.vue'
import { useChartPalette } from '@/theme/reportVariables'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { LoaderCircle } from '@lucide/vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import StatusBadge from '@/components/common/StatusBadge.vue'
import { chartLabelSize } from '../theme/reportVariables'
import { reportAsyncError } from '../api/browserObservations.ts'

import type { LeadershipReport } from '../types/reports'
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
import { getAlarmStatus, listAlarmIncidents } from '../api/alarms.ts'
import { getEnergyMonth } from '../api/energy.ts'
import { getLeadershipReport } from '../api/cutting.ts'
import { cuttingOverviewFreshness } from '../api/productionOverview.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_POLL_LIMIT, reportIsRefreshing, waitForReportPoll } from '../api/reportRequests'
import AppIcon from '@/components/common/AppIcon.vue'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'
import HomeSectionHeader from '@/components/home/HomeSectionHeader.vue'
import { formatChineseDate, formatChineseDateTime } from '../utils/dateDisplay.ts'
import { formatDeviceDisplay } from '../utils/deviceDisplay.ts'
import { useAppStore } from '@/store/modules/app'
import { deviceSelection } from '../state/devices.ts'
import { monthlyComparisonText } from '../utils/comparisonMetrics'

use([BarChart, LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const app = useAppStore()
const theme = useChartPalette()
const reportDate = ref(reportToday())
const reportMonth = computed(() => reportDate.value.slice(0, 7))
const overviewLoading = ref(true)
const energyLoading = ref(true)
const alarmLoading = ref(true)
const overview = ref<LeadershipReport | null>(null)
const energy = ref<EnergyMonthReport | null>(null)
const alarmStatus = ref<AlarmStatus | null>(null)
const incidents = ref<AlarmIncident[]>([])
const moduleLabels = { production: '生产统计', energy: '能耗', alarms: '最近告警' }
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
const dailyRecords = computed(() => [...(overview.value?.daily_records || [])].sort((left, right) => left.period_start.localeCompare(right.period_start)))
const activeDays = computed(() => overview.value?.active_day_count ?? 0)
const elapsedDays = computed(() => Number(reportDate.value.slice(8)))
const idleDays = computed(() => elapsedDays.value - activeDays.value)
const energySummary = computed<Partial<EnergyMonthReport['summary']>>(() => energy.value?.summary || {})
const energyConnected = computed(() => energy.value?.energy_connected !== false)
const electricity = computed(() => energySummary.value.electricity?.value)
const gas = computed(() => energySummary.value.gas?.value)
const metricSeries = computed(() => ({
  tasks: dailyRecords.value.map((item) => item.task_count),
  length: dailyRecords.value.map((item) => item.cut_length_m),
  hours: dailyRecords.value.map((item) => item.work_time_seconds == null ? null : item.work_time_seconds / 3600),
}))

const quickLinks = [
  { to: '/admin/reports/leadership', title: '领导报表', icon: 'leadership' },
  { to: '/admin/reports/workshop', title: '车间报表', icon: 'factory' },
  { to: '/admin/reports/equipment', title: '设备报表', icon: 'equipment' },
]
const severityText: Record<string, string> = { critical: '严重', high: '高', medium: '一般', low: '提示' }

const workSeconds = computed(() => overview.value?.current_month_total.work_time_seconds ?? null)
const workHours = computed(() => workSeconds.value == null ? null : Math.floor(workSeconds.value / 3600))
const workUnit = computed(() => workSeconds.value == null ? '' : `小时 ${String(Math.floor((workSeconds.value % 3600) / 60)).padStart(2, '0')}分`)

const taskComparison = computed(() => monthlyComparisonText(overview.value?.comparison_metrics.task_count))
const lengthComparison = computed(() => monthlyComparisonText(overview.value?.comparison_metrics.cut_length_m))
const timeComparison = computed(() => monthlyComparisonText(overview.value?.comparison_metrics.work_time_seconds))
const overviewStatus = computed(() => !overview.value ? '' : moduleErrors.value.production ? '刷新失败'
  : overviewLoading.value || overviewFreshness.value.refreshing ? '正在更新' : overview.value.source_mode === 'demo' ? '演示数据'
  : overviewFreshness.value.stale ? '历史结果' : total.value.task_count === 0 ? '本月无生产记录' : '')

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
      color: [theme.value.lengthColor, theme.value.durationColor],
      tooltip: { trigger: 'axis', borderWidth: 0, backgroundColor: theme.value.popoverColor, textStyle: { color: theme.value.textColor1, fontSize: chartLabelSize } },
      legend: { top: 4, right: 8, itemWidth: 11, itemHeight: 7, textStyle: { color: theme.value.textColor3, fontSize: chartLabelSize } },
      grid: { left: 48, right: 44, top: 38, bottom: 31 },
      xAxis: { type: 'category', data: rows.map((item) => item.period_start.slice(5)), axisTick: { show: false }, axisLine: { lineStyle: { color: theme.value.borderColor } }, axisLabel: { color: theme.value.textColor3, fontSize: chartLabelSize } },
      yAxis: [{ type: 'value', splitNumber: 3, splitLine: { lineStyle: { color: theme.value.dividerColor } }, axisLabel: { color: theme.value.textColor3, fontSize: chartLabelSize } }, { type: 'value', splitNumber: 3, splitLine: { show: false }, axisLabel: { show: false } }],
      series: [
        { name: '切割长度（米）', type: 'bar', barMaxWidth: 28, data: metricSeries.value.length.slice(-7).map(value => value?.toFixed(1) ?? null), itemStyle: { borderRadius: [2, 2, 0, 0] } },
        { name: '设备工时（小时）', type: 'line', yAxisIndex: 1, smooth: true, symbolSize: 6, data: metricSeries.value.hours.slice(-7).map(value => value?.toFixed(1) ?? null), lineStyle: { width: 2 }, areaStyle: { opacity: .06 } },
      ],
    }, true)
  } else if (trendChart) { trendChart.dispose(); trendChart = null }
  if (statusElement.value && overview.value) {
    statusChart ||= init(statusElement.value)
    const active = activeDays.value
    statusChart.setOption<EChartsOption>({
      animationDuration: app.reducedMotion ? 0 : 300,
      textStyle: { fontFamily: theme.value.fontFamily },
      color: [theme.value.successColor, theme.value.dividerColor],
      tooltip: { backgroundColor: theme.value.popoverColor, borderColor: theme.value.borderColor, textStyle: { color: theme.value.textColor1 }, trigger: 'item', formatter: '{b}：{c} 天' },
      series: [{ type: 'pie', radius: ['61%', '79%'], center: ['50%', '50%'], label: { show: false }, emphasis: { scaleSize: 3 }, data: [{ name: '生产日', value: active }, { name: '无生产记录', value: idleDays.value }] }],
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
  <div class="overview-page min-h-[500px] flex flex-col items-stretch gap-4 overflow-hidden max-sm:overflow-auto">
    <header class="page-heading">
      <ReportHeading kind="cutting">产线概览</ReportHeading>
      <time :datetime="reportDate">{{ formatChineseDate(reportDate) }}</time>
    </header>

    <FeedbackAlert v-if="error" title="部分概览数据读取失败" severity="error" role="alert">
      <div class="flex items-center flex-wrap gap-3"><span>{{ error }}未能更新</span><Button size="sm" variant="outline" @click="loadDashboard(true)">重试失败项目</Button></div>
    </FeedbackAlert>

    <Card class="px-6" >
      <section class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4" aria-label="本月生产概况">
        <HomeKpiCard class="border-0 border-b border-solid border-[var(--theme-divider-color)] sm:border-r xl:border-b-0" title="本月任务" color="rgb(var(--info-color))" :value="overview ? total.task_count : null" unit="项" :status="overviewStatus || (overview ? taskComparison.text : '')" :direction="overviewStatus ? 'flat' : taskComparison.direction" :series="metricSeries.tasks" :loading="(overviewLoading || overviewPreparing) && !overview" />
        <HomeKpiCard class="border-0 border-b border-solid border-[var(--theme-divider-color)] xl:border-r xl:border-b-0" title="切割长度" color="rgb(var(--length-color))" :value="overview ? total.cut_length_m : null" :precision="1" unit="米" :status="overview ? lengthComparison.text : ''" :direction="lengthComparison.direction" :series="metricSeries.length" :loading="(overviewLoading || overviewPreparing) && !overview" />
        <HomeKpiCard class="border-0 border-b border-solid border-[var(--theme-divider-color)] sm:border-b-0 sm:border-r" title="设备工时" color="rgb(var(--duration-color))" :value="workHours" :unit="workUnit" :status="overview ? timeComparison.text : ''" :direction="timeComparison.direction" :series="metricSeries.hours" :loading="(overviewLoading || overviewPreparing) && !overview" />
        <div class="min-w-0 flex flex-col items-stretch justify-center gap-2 p-4" aria-label="生产天数与能耗">
          <div class="flex items-center justify-between gap-2 border-0 border-solid border-b border-[var(--theme-divider-color)] px-3 py-2">
            <div class="flex flex-col items-stretch gap-1"><span class="text-muted-foreground text-[length:var(--font-kpi-label)]">生产天数</span><Skeleton style="width:48px;height:24px" v-if="(overviewLoading || overviewPreparing) && !overview" /><span v-else class="text-[length:var(--font-kpi-value)] font-semibold leading-[1.2] tracking-tight tabular-nums">{{ overview ? activeDays : '暂无数据' }} <span v-if="overview" class="ml-1 text-xs font-normal tracking-normal text-muted-foreground">天</span></span></div>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div v-for="item in [{ label: '电耗', value: electricity, unit: energy?.units?.electricity || 'kWh' }, { label: '气耗', value: gas, unit: energy?.units?.gas || 'Nm³' }]" :key="item.label" class="min-w-0 px-3 py-2" :aria-label="item.label">
              <div class="mb-1 flex items-center gap-1"><span class="text-muted-foreground text-[length:var(--font-kpi-label)]">{{ item.label }}</span></div>
              <Skeleton style="width:80%;height:22px" v-if="energyLoading && !energy" aria-label="正在获取能耗数据" role="status" />
              <span v-else class="break-words tabular-nums">{{ !energyConnected ? '暂未接入' : item.value == null ? moduleErrors.energy && !energy ? '读取失败' : '暂无数据' : item.value.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }} <span v-if="energyConnected && item.value != null" class="text-muted-foreground text-[length:var(--font-auxiliary)]">{{ item.unit }}</span></span>
            </div>
          </div>
        </div>
      </section>
    </Card>

    <section class="grid grid-cols-1 gap-4 xl:grid-cols-3" aria-label="生产看板">
      <Card class="gap-4 p-4 xl:col-span-2" aria-labelledby="trend-card-title">
        <HomeSectionHeader heading-id="trend-card-title" title="生产趋势" icon="trend" to="/admin/reports/leadership" action="近7天" />
        <Transition name="fade-slide" mode="out-in">
          <div v-if="(overviewLoading || overviewPreparing) && !overview" key="loading" class="h-[var(--chart-height)] flex items-center justify-center" role="status"><LoaderCircle class="size-4 animate-spin" /><span class="text-muted-foreground ml-3">{{ overviewPreparing ? '正在准备生产统计…' : '正在获取生产数据…' }}</span></div>
          <div v-else-if="!overview || !dailyRecords.length" key="empty" class="text-sm text-muted-foreground h-[var(--chart-height)] flex items-center justify-center">{{ moduleErrors.production && !overview ? '生产统计读取失败' : '暂无趋势数据' }}</div>
          <div v-else key="chart" ref="trendElement" class="h-[var(--chart-height)] w-full" role="img" aria-label="近七天切割长度与设备工时趋势图"></div>
        </Transition>
      </Card>
      <Card class="gap-4 p-4"  aria-labelledby="status-card-title">
        <HomeSectionHeader heading-id="status-card-title" title="生产状态" icon="activity" to="/admin/reports/workshop" action="查看全部" />
        <Transition name="fade-slide" mode="out-in">
          <div v-if="(overviewLoading || overviewPreparing) && !overview" key="loading" class="h-[var(--chart-height)] flex items-center justify-center" role="status"><LoaderCircle class="size-4 animate-spin" /></div>
          <div v-else-if="!overview" key="empty" class="text-sm text-muted-foreground h-[var(--chart-height)] flex items-center justify-center">{{ moduleErrors.production ? '生产状态读取失败' : '暂无生产状态' }}</div>
          <div v-else key="status" class="flex flex-col items-stretch gap-3">
            <div class="relative mx-auto h-[150px] w-[180px]">
              <div ref="statusElement" class="h-full w-full" role="img" aria-label="本月生产日状态图"></div>
              <div class="pointer-events-none absolute inset-0 flex items-center justify-center flex-col" aria-hidden="true"><span class="text-[length:var(--overview-days-size)] font-semibold leading-[1.2] tracking-tight tabular-nums">{{ activeDays }}</span><span class="text-muted-foreground text-[length:var(--font-kpi-label)]">生产天数</span></div>
            </div>
            <div class="flex items-center justify-between gap-2 text-[length:var(--font-auxiliary)]"><span class="text-foreground">生产日</span><span>{{ activeDays }} 天</span><span class="text-muted-foreground">{{ elapsedDays ? Math.round(activeDays / elapsedDays * 100) : 0 }}%</span></div>
            <div class="flex items-center justify-between gap-2 text-[length:var(--font-auxiliary)]"><span class="text-muted-foreground">无生产记录</span><span>{{ idleDays }} 天</span><span class="text-muted-foreground">统计周期 {{ elapsedDays }} 天</span></div>
          </div>
        </Transition>
      </Card>
      <Card class="gap-4 p-4 xl:col-span-2 xl:max-h-[var(--overview-list-height)]" aria-labelledby="alarm-card-title">
        <HomeSectionHeader heading-id="alarm-card-title" title="最近告警" icon="alarm" to="/admin/alarms" action="查看全部" />
        <Transition name="fade" mode="out-in">
          <div v-if="alarmLoading && !alarmStatus" key="loading" class="h-full min-h-[var(--overview-loading-height)] flex items-center justify-center" role="status"><LoaderCircle class="size-4 animate-spin" /></div>
          <div v-else-if="!incidents.length" key="empty" class="text-sm text-muted-foreground h-full min-h-[var(--overview-empty-height)] flex items-center justify-center">{{ moduleErrors.alarms && !alarmStatus ? '告警读取失败' : alarmStatus?.enabled ? '当前暂无告警' : '告警监控未启用' }}</div>
          <div v-else key="alarms" class="flex flex-col items-stretch gap-2">
            <RouterLink v-for="item in incidents.slice(0, 3)" :key="item.incident_id" to="/admin/alarms" class="h-[var(--overview-row-height)] min-w-0 flex flex-col items-stretch gap-1 rounded-md p-1 no-underline transition-colors hover:bg-primary/10">
              <div class="flex items-center justify-between gap-2"><span class="min-w-0 flex-1 truncate">{{ item.alarm_desc || item.alarm_code || '设备告警' }}</span><StatusBadge :severity="item.status === 'open' ? 'error' : 'default'">{{ item.status === 'open' ? '未解除' : '已解除' }}</StatusBadge></div>
              <span class="text-muted-foreground truncate text-[length:var(--font-auxiliary)] leading-[var(--overview-note-height)]">{{ severityText[item.severity] || '告警' }} · {{ formatDeviceDisplay(item.machine_no) || '切割设备' }} · {{ item.alarm_class || '运行监控' }}</span>
              <span class="text-muted-foreground truncate text-[length:var(--font-auxiliary)] leading-[var(--overview-note-height)]">{{ formatChineseDateTime(item.last_seen_at) }}</span>
            </RouterLink>
          </div>
        </Transition>
      </Card>
      <Card class="gap-4 p-4"  aria-labelledby="quick-card-title">
        <HomeSectionHeader heading-id="quick-card-title" title="快捷入口" icon="grid" />
        <nav class="grid grid-cols-1 gap-4" aria-label="核心报表快速入口">
          <RouterLink v-for="item in quickLinks" :key="item.to" :to="item.to" class="flex items-center gap-3 rounded-md p-3 text-foreground no-underline transition-colors hover:bg-primary/10 focus-visible:outline-primary">
            <span class="h-[36px] w-[36px] flex items-center justify-center shrink-0 rounded-md bg-primary/10 text-primary"><AppIcon :name="item.icon" :size="20" tone="current" /></span><span class="flex-1">{{ item.title }}</span><AppIcon name="chevron-right" :size="16" tone="current" class="text-primary" />
          </RouterLink>
        </nav>
      </Card>
    </section>
  </div>
</template>

<style scoped>
.overview-page {
  --overview-days-size: var(--font-kpi-value);
  --overview-list-height: 300px;
  --overview-row-height: 72px;
  --overview-loading-height: 180px;
  --overview-note-height: 16px;
  --overview-empty-height: 120px;
}
.page-heading time { color:var(--text-color-3); font-size:var(--font-auxiliary); }
</style>
