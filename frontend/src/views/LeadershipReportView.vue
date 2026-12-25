<script setup lang="ts">
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import AppPagination from '@/components/common/AppPagination.vue'
import PageSizeSelect from '@/components/common/PageSizeSelect.vue'
import { Button } from '@/components/ui/button'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { reportAsyncError } from '../api/browserObservations.ts'
import { reportToday } from '../api/reportDates.ts'
import { useLeadershipReportQuery } from '../composables/useLeadershipReportQuery'
import { useLeadershipReportData } from '../composables/useLeadershipReportData'
import { useLeadershipReportCharts } from '../composables/useLeadershipReportCharts'
import { useDeviceSwitchQuery } from '../composables/useDeviceSwitchQuery.ts'
import { queryDateRange } from '../utils/reportRouteState.ts'
import { formatChineseDate, formatChineseMonth } from '../utils/dateDisplay.ts'
import type { LeadershipPeriodRecord, ReportCreateRequest } from '../types/reports'
import type { ExportFormat } from '../types/api'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'

defineProps<{ exporting?: boolean }>()
const emit = defineEmits<{ export: [payload: ReportCreateRequest, format: ExportFormat] }>()

const route = useRoute()
const router = useRouter()
const today = reportToday()
const routeRange = queryDateRange(route.query)
const pageActive = ref(true)
let routeStateReady = false

const {
  periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd, monthlyPeriodStart,
  monthlyPeriodEnd, defaultMonthlyView, report, monthlyReport,
  loading, monthlyLoading, refreshLoading, error, dateQueryDirty,
  routeStateQuery, cancelReportRequest, snapshot, loadReport,
  restoreRouteState, loadDefaultReport, scheduleRefreshPoll, retryReport, refreshAnalysisReport, refreshCachedReport,
} = useLeadershipReportQuery({
  route, router, today, routeRange, pageActive,
  renderCharts: options => renderCharts(options),
})

const {
  dailyRecords, dailyChartRecords, metricSeries, monthlyRecords, total,
  monthlyTotal, roundNumber, formatLength, formatDuration,
  metricChanges, comparisonLabel,
} = useLeadershipReportData({ report, monthlyReport, appliedPeriodStart, appliedPeriodEnd, defaultMonthlyView })

const {
  dailyChartEl, monthlyChartEl, renderCharts, disposeCharts,
  startResizeListening, stopResizeListening, chartsMissing,
} = useLeadershipReportCharts({
  report, monthlyReport, dailyChartRecords, monthlyRecords,
  pageActive, roundNumber, formatLength,
})

useDeviceSwitchQuery('leadership-report', routeStateQuery)

const dailyMode = ref<'both' | 'chart' | 'table'>('both')
const dailySortKey = ref<'date' | 'tasks' | 'cut' | 'groove'>('date')
const dailySortDir = ref<1 | -1>(-1)
const dailyPage = ref(1)
const dailyPageSize = ref(5)

const wkNames = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
const intFmt = new Intl.NumberFormat('zh-CN')

function formatInt(value: number | null | undefined) {
  return value == null || !Number.isFinite(value) ? '--' : intFmt.format(value)
}

function formatShortDate(iso: string) {
  const parts = iso.split('-')
  if (parts.length !== 3) return iso
  return `${parts[1]}月${parts[2]}日`
}

function formatWeekday(iso: string) {
  const date = new Date(`${iso}T00:00:00`)
  return Number.isNaN(date.getTime()) ? '' : wkNames[date.getDay()]
}

const appliedRangePill = computed(() => {
  if (!appliedPeriodStart.value || !appliedPeriodEnd.value) return ''
  if (appliedPeriodStart.value === appliedPeriodEnd.value) return formatChineseDate(appliedPeriodStart.value)
  const sameYear = appliedPeriodStart.value.slice(0, 4) === appliedPeriodEnd.value.slice(0, 4)
  return sameYear
    ? `${formatChineseDate(appliedPeriodStart.value)} – ${appliedPeriodEnd.value.slice(5, 7)}月${appliedPeriodEnd.value.slice(8, 10)}日`
    : `${formatChineseDate(appliedPeriodStart.value)} – ${formatChineseDate(appliedPeriodEnd.value)}`
})

const monthlyRangeLabel = computed(() => {
  if (!monthlyPeriodStart.value || !monthlyPeriodEnd.value) return ''
  const sameYear = monthlyPeriodStart.value.slice(0, 4) === monthlyPeriodEnd.value.slice(0, 4)
  return sameYear
    ? `${formatChineseMonth(monthlyPeriodStart.value)} – ${monthlyPeriodEnd.value.slice(5, 7)}月`
    : `${formatChineseMonth(monthlyPeriodStart.value)} – ${formatChineseMonth(monthlyPeriodEnd.value)}`
})

const grooveShare = computed(() => {
  const cut = total.value.cut_length_m
  const groove = total.value.groove_length_m
  if (cut == null || groove == null || cut <= 0) return null
  return `${((groove / cut) * 100).toFixed(1)}%`
})

const workTimeParts = computed(() => {
  const seconds = total.value.work_time_seconds
  if (seconds == null || !Number.isFinite(seconds)) return null
  const rounded = Math.max(0, Math.round(seconds))
  const hours = Math.floor(rounded / 3600)
  const minutes = Math.floor((rounded % 3600) / 60)
  return { hours: String(hours), minutes: String(minutes).padStart(2, '0') }
})

function deltaMeta(key: 'cutLength' | 'grooveLength' | 'taskCount' | 'workTime') {
  const change = metricChanges.value[key]
  if (!change) return null
  const neutral = key === 'workTime' || change.direction === 'flat'
  const prefix = change.direction === 'up' ? '+' : change.direction === 'down' ? '-' : ''
  return {
    text: `${prefix}${change.value}%`,
    title: `${comparisonLabel.value} ${prefix}${change.value}%`,
    cls: neutral ? 'flat' : change.direction === 'down' ? 'down' : 'up',
  }
}

function sparkBars(values: (number | null)[]) {
  const tail = values.slice(-7)
  if (!tail.length) return []
  const positive = tail.filter((v): v is number => v != null && Number.isFinite(v) && v > 0)
  const max = Math.max(...positive, 1)
  return tail.map((value, index) => ({
    key: `${index}-${value ?? 'null'}`,
    height: value == null || value <= 0 ? 12 : Math.max(16, Math.round((value / max) * 100)),
    empty: value == null || value <= 0,
    last: index === tail.length - 1,
  }))
}

const cutSparks = computed(() => sparkBars(metricSeries.value.cutLength))
const grooveSparks = computed(() => sparkBars(metricSeries.value.grooveLength))
const taskSparks = computed(() => sparkBars(metricSeries.value.taskCount))

const timeSparkPath = computed(() => {
  const tail = metricSeries.value.workTime.slice(-7)
  const valid = tail.filter((v): v is number => v != null && Number.isFinite(v) && v >= 0)
  if (valid.length < 2) return null
  const max = Math.max(...valid, 1)
  const pts = tail.flatMap((value, index) => {
    if (value == null || !Number.isFinite(value)) return []
    return [{ x: (index / Math.max(tail.length - 1, 1)) * 174 + 3, y: 21 - (value / max) * 17 }]
  })
  if (pts.length < 2) return null
  let d = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(0, i - 1)]
    const p1 = pts[i]
    const p2 = pts[i + 1]
    const p3 = pts[Math.min(pts.length - 1, i + 2)]
    d += ` C${(p1.x + (p2.x - p0.x) / 6).toFixed(1)},${(p1.y + (p2.y - p0.y) / 6).toFixed(1)} ${(p2.x - (p3.x - p1.x) / 6).toFixed(1)},${(p2.y - (p3.y - p1.y) / 6).toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)}`
  }
  const last = pts[pts.length - 1]
  return { d, last }
})

const sortedDailyRows = computed(() => {
  const rows = [...dailyRecords.value]
  rows.sort((a, b) => {
    if (dailySortKey.value === 'date') return a.period_start.localeCompare(b.period_start) * dailySortDir.value
    const field = dailySortKey.value === 'tasks' ? 'task_count' : dailySortKey.value === 'cut' ? 'cut_length_m' : 'groove_length_m'
    const av = a[field]
    const bv = b[field]
    if (av == null && bv == null) return 0
    if (av == null) return 1
    if (bv == null) return -1
    return (av - bv) * dailySortDir.value
  })
  return rows
})

const dailyTotalPages = computed(() => Math.max(1, Math.ceil(sortedDailyRows.value.length / dailyPageSize.value)))
const dailyPageStart = computed(() => (Math.min(dailyPage.value, dailyTotalPages.value) - 1) * dailyPageSize.value)
const pagedDailyRows = computed(() => sortedDailyRows.value.slice(dailyPageStart.value, dailyPageStart.value + dailyPageSize.value))

const orderedMonthlyRows = computed(() => [...monthlyRecords.value].sort((a, b) => b.period_start.localeCompare(a.period_start)))

function toggleDailySort(key: 'date' | 'tasks' | 'cut' | 'groove') {
  if (dailySortKey.value === key) dailySortDir.value = dailySortDir.value === -1 ? 1 : -1
  else {
    dailySortKey.value = key
    dailySortDir.value = -1
  }
  dailyPage.value = 1
}

function lengthCoverage(rows: LeadershipPeriodRecord[]) {
  const cut = rows.reduce((sum, row) => sum + (row.missing_cut_length_count ?? 0), 0)
  const groove = rows.reduce((sum, row) => sum + (row.missing_groove_length_count ?? 0), 0)
  return [cut && `切割长度缺测 ${cut} 项`, groove && `坡口长度缺测 ${groove} 项`].filter(Boolean).join('，')
}

const dailyCoverage = computed(() => {
  if (!pageActive.value || (defaultMonthlyView.value && queryDateRange(route.query))) return ''
  return lengthCoverage(dailyRecords.value)
})
const monthlyCoverage = computed(() => lengthCoverage(monthlyRecords.value))

watch([dailyCoverage, appliedRangePill], ([coverage], _, onCleanup) => {
  if (!coverage) return
  const id = toast.warning(`当前区间${coverage}`, {
    description: '空值和负值不计入长度汇总，0 米正常计入。',
    duration: 4000, closeButton: true,
  })
  onCleanup(() => toast.dismiss(id))
})

const analysisReady = computed(() => Boolean(
  pageActive.value
  && report.value
  && (!defaultMonthlyView.value || !queryDateRange(route.query))
  && monthlyReport.value?.analysis_summary_source_version
  && snapshot.value.data_as_of
  && !loading.value
  && !monthlyLoading.value,
))

const exportDisabled = computed(() => loading.value || !report.value || !snapshot.value.data_as_of || snapshot.value.refreshing)

function submitQuery() {
  if (loading.value) return
  const task = report.value && !dateQueryDirty.value ? refreshAnalysisReport() : loadReport(false)
  task?.catch(reportAsyncError)
}

async function applyPeriod() {
  await nextTick()
  submitQuery()
}

function pausePage(dispose = false) {
  if (pageActive.value) {
    pageActive.value = false
    cancelReportRequest()
    stopResizeListening()
  }
  if (dispose) disposeCharts()
}

function exportReport(format: ExportFormat = 'html') {
  emit('export', {
    report_type: 'leadership',
    report_date: appliedPeriodStart.value,
    period_start: appliedPeriodStart.value,
    period_end: appliedPeriodEnd.value,
    project_code: null,
    ship_no: null,
    parameters: {
      chart_type: 'bar',
      summary_period_start: monthlyPeriodStart.value,
      summary_period_end: monthlyPeriodEnd.value,
    },
  }, format)
}

watch([appliedPeriodStart, appliedPeriodEnd, dailyPageSize], () => { dailyPage.value = 1 })
watch(() => dailyRecords.value.length, () => {
  if (dailyPage.value > dailyTotalPages.value) dailyPage.value = dailyTotalPages.value
})
watch(dailyMode, async mode => {
  if (mode !== 'table') {
    await nextTick()
    renderCharts({ primary: true, monthly: false })
  }
})
watch([dailyChartEl, monthlyChartEl], () => {
  nextTick(() => renderCharts()).catch(reportAsyncError)
})
watch(() => route.query, async (query, previous) => {
  if (routeStateReady && pageActive.value && route.name === 'leadership-report') {
    const preserveDraft = query.start === previous.start && query.end === previous.end
    if (!await restoreRouteState({ preserveDraft }) && !preserveDraft) scheduleRefreshPoll()
  }
}, { deep: true })

onMounted(async () => {
  const initialQuery = route.query
  await loadDefaultReport()
  routeStateReady = true
  if (pageActive.value && (routeRange || route.query !== initialQuery)) {
    if (!await restoreRouteState()) scheduleRefreshPoll()
  }
})
onActivated(async () => {
  const isActive = () => pageActive.value
  pageActive.value = true
  await nextTick()
  if (!isActive()) return
  startResizeListening()
  if (routeStateReady && await restoreRouteState()) return
  if (!report.value && !loading.value) await loadDefaultReport()
  else if (chartsMissing()) renderCharts()
  if (routeStateReady) refreshCachedReport()?.catch(reportAsyncError)
  scheduleRefreshPoll(true)
})
onDeactivated(pausePage)
onBeforeUnmount(() => pausePage(true))

const dailyColumns = computed(() => [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '日期', min: 152, max: 192, grow: 1, sort: { direction: dailySortKey.value === 'date' ? dailySortDir.value : undefined, toggle: () => toggleDailySort('date') } },
  { key: 'c2', title: '任务数', ...columnWidths.metric, align: 'right', sort: { direction: dailySortKey.value === 'tasks' ? dailySortDir.value : undefined, toggle: () => toggleDailySort('tasks') } },
  { key: 'c3', title: '切割长度（米）', ...columnWidths.length, align: 'right', sort: { direction: dailySortKey.value === 'cut' ? dailySortDir.value : undefined, toggle: () => toggleDailySort('cut') } },
  { key: 'c4', title: '坡口长度（米）', ...columnWidths.length, align: 'right', sort: { direction: dailySortKey.value === 'groove' ? dailySortDir.value : undefined, toggle: () => toggleDailySort('groove') } },
  { key: 'c5', title: '切割时长', ...columnWidths.metric, align: 'right' },
] as const)

const monthlyColumns = [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '月份', ...columnWidths.month },
  { key: 'c2', title: '任务数', ...columnWidths.metric, align: 'right' },
  { key: 'c3', title: '切割长度（米）', ...columnWidths.length, align: 'right' },
  { key: 'c4', title: '坡口长度（米）', ...columnWidths.length, align: 'right' },
  { key: 'c5', title: '切割时长', ...columnWidths.metric, align: 'right' },
] as const
</script>

<template>
  <div class="lr-page">
    <!-- 开放式页头 + 紧凑操作栏 -->
    <header class="lr-head">
      <div class="lr-head-left">
        <h1>领导报表</h1>
        <span v-if="report && snapshot.data_as_of" class="lr-range-pill">
          <i aria-hidden="true" />
          {{ appliedRangePill }}
        </span>
      </div>
      <div class="lr-query-bar">
        <DualDateRangePicker
          v-model:start-date="periodStart"
          v-model:end-date="periodEnd"
          :anchor-date="today"
          :disabled="loading"
          @apply="applyPeriod"
          @validation-error="error = $event"
        />
        <Button size="sm"
          type="button"
          data-slot="lr-submit"
          :disabled="loading"
          @click="submitQuery"
        >
          {{ loading && (!report || dateQueryDirty) ? '查询中' : dateQueryDirty ? '应用筛选' : report ? '更新报表' : '查询报表' }}
        </Button>
        <div class="lr-export">
          <ReportExportMenu :disabled="exportDisabled" :loading="exporting" @select="exportReport" />
        </div>
      </div>
    </header>

    <!-- 查询反馈 -->
    <slot />
    <FeedbackAlert v-if="dateQueryDirty && (!loading || report)" severity="warning" class="py-2">
      {{ report && snapshot.data_as_of ? `草稿区间尚未应用，当前仍显示 ${appliedRangePill}` : '所选区间尚未成功查询' }}
    </FeedbackAlert>
    <ReportFeedback
      v-if="error && report"
      type="error"
      title="报表更新失败"
      :message="error"
      action-label="重新查询"
      dismissible
      @action="retryReport"
      @dismiss="error = ''"
    />
    <ReportDataStatus v-else-if="report" status-only :meta="{ report_data: report.meta?.report_data ?? snapshot }" />

    <!-- 1 + 3 产出主卡（涨海青 / 跌玫红，时长保持中性） -->
    <section class="lr-kpi-card" aria-label="区间汇总" :aria-busy="loading">
      <div class="lr-kpi-col">
        <div class="lr-kpi-lbl">
          <i class="lr-sw teal" aria-hidden="true" />
          <span>切割长度</span>
          <span v-if="deltaMeta('cutLength')" class="lr-delta" :class="deltaMeta('cutLength')!.cls" :title="deltaMeta('cutLength')!.title">
            {{ deltaMeta('cutLength')!.text }}
          </span>
        </div>
        <div class="lr-kpi-val-row">
          <span class="lr-kpi-hero" :class="{ muted: total.cut_length_m == null }">{{ formatLength(total.cut_length_m) }}</span>
          <span class="lr-kpi-unit">米</span>
        </div>
        <div class="lr-sparks teal" aria-hidden="true">
          <i v-for="bar in cutSparks" :key="bar.key" :class="{ last: bar.last, empty: bar.empty }" :style="{ height: `${bar.height}%` }" />
        </div>
      </div>

      <div class="lr-kpi-col">
        <div class="lr-kpi-lbl">
          <i class="lr-sw amber" aria-hidden="true" />
          <span>坡口长度</span>
          <span v-if="grooveShare" class="lr-share">{{ grooveShare }}</span>
          <span v-if="deltaMeta('grooveLength')" class="lr-delta" :class="deltaMeta('grooveLength')!.cls" :title="deltaMeta('grooveLength')!.title">
            {{ deltaMeta('grooveLength')!.text }}
          </span>
        </div>
        <div class="lr-kpi-val-row">
          <span class="lr-kpi-val" :class="{ muted: total.groove_length_m == null }">{{ formatLength(total.groove_length_m) }}</span>
          <span class="lr-kpi-unit">米</span>
        </div>
        <div class="lr-sparks amber" aria-hidden="true">
          <i v-for="bar in grooveSparks" :key="bar.key" :class="{ last: bar.last, empty: bar.empty }" :style="{ height: `${bar.height}%` }" />
        </div>
      </div>

      <div class="lr-kpi-col">
        <div class="lr-kpi-lbl">
          <i class="lr-sw slate" aria-hidden="true" />
          <span>完成任务</span>
          <span v-if="deltaMeta('taskCount')" class="lr-delta" :class="deltaMeta('taskCount')!.cls" :title="deltaMeta('taskCount')!.title">
            {{ deltaMeta('taskCount')!.text }}
          </span>
        </div>
        <div class="lr-kpi-val-row">
          <span class="lr-kpi-val" :class="{ muted: total.task_count == null }">{{ formatInt(total.task_count) }}</span>
          <span class="lr-kpi-unit">项</span>
        </div>
        <div class="lr-sparks slate" aria-hidden="true">
          <i v-for="bar in taskSparks" :key="bar.key" :class="{ last: bar.last, empty: bar.empty }" :style="{ height: `${bar.height}%` }" />
        </div>
      </div>

      <div class="lr-kpi-col">
        <div class="lr-kpi-lbl">
          <i class="lr-sw sky" aria-hidden="true" />
          <span>切割时长</span>
          <span v-if="deltaMeta('workTime')" class="lr-delta flat" :title="deltaMeta('workTime')!.title">
            {{ deltaMeta('workTime')!.text }}
          </span>
        </div>
        <div class="lr-kpi-val-row">
          <span v-if="workTimeParts" class="lr-kpi-val">
            {{ workTimeParts.hours }}<span class="lr-unit-sm">时</span>{{ workTimeParts.minutes }}<span class="lr-unit-sm">分</span>
          </span>
          <span v-else class="lr-kpi-val muted">--</span>
        </div>
        <svg class="lr-spark-svg" viewBox="0 0 180 24" preserveAspectRatio="none" aria-hidden="true">
          <template v-if="timeSparkPath">
            <path :d="timeSparkPath.d" fill="none" class="lr-spark-line" stroke-width="1.75" stroke-linecap="round" vector-effect="non-scaling-stroke" />
            <circle :cx="timeSparkPath.last.x" :cy="timeSparkPath.last.y" r="2.7" class="lr-spark-dot" stroke-width="1.6" vector-effect="non-scaling-stroke" />
          </template>
          <line v-else x1="0" y1="20" x2="180" y2="20" class="lr-spark-base" stroke-width="1.5" vector-effect="non-scaling-stroke" />
        </svg>
      </div>
    </section>

    <!-- 卡片 ①：区间每日趋势 -->
    <section class="lr-card" aria-label="区间每日趋势">
      <div class="lr-card-head">
        <div class="lr-card-title">
          <h2>生产趋势</h2>
          <span v-if="dailyRecords.length" class="lr-card-count">{{ dailyRecords.length }} 天</span>
          <div class="trend-legend" aria-hidden="true">
            <span><i class="teal" />切割长度 (m)</span>
            <span><i class="amber" />坡口长度 (m)</span>
            <span><i class="sky line" />切割工时 (h)</span>
          </div>
        </div>
        <ToggleGroup type="single" :model-value="dailyMode" size="sm" :spacing="1" class="flex-wrap" aria-label="展示模式">
          <ToggleGroupItem value="both" data-slot="lr-mode" @click="dailyMode = 'both'">图 + 表</ToggleGroupItem>
          <ToggleGroupItem value="chart" data-slot="lr-mode" @click="dailyMode = 'chart'">仅图表</ToggleGroupItem>
          <ToggleGroupItem value="table" data-slot="lr-mode" @click="dailyMode = 'table'">仅明细</ToggleGroupItem>
        </ToggleGroup>
      </div>

      <ReportPanelState v-if="(loading || refreshLoading) && !dailyRecords.length" type="loading" class="min-h-28" title="正在读取区间生产数据…" />
      <ReportPanelState v-else-if="error && !snapshot.data_as_of" type="error" class="min-h-28"
        title="区间生产数据读取失败" :message="error" action-label="重新查询" @action="retryReport" />
      <ReportPanelState v-else-if="snapshot.data_as_of && !dailyRecords.length" class="min-h-28" title="所选区间暂无已完成任务" />
      <template v-else>
        <div v-show="dailyMode !== 'table'" class="lr-chart-wrap">
          <div ref="dailyChartEl" class="lr-chart" role="img" aria-label="区间每日趋势图" />
        </div>
        <div v-show="dailyMode !== 'chart'" class="min-w-0">
          <AppReportTable table-id="leadership-daily" aria-label="每日生产明细"
            :columns="dailyColumns" :items="pagedDailyRows" :row-key="row => row.period_start"
            :paginate="false" :max-height="null" :page="dailyPage" :page-size="dailyPageSize" :total="sortedDailyRows.length" summary
          >

            <template #header-c3><i class="lr-th-dot teal" />切割长度（米）</template>
            <template #header-c4><i class="lr-th-dot amber" />坡口长度（米）</template>
            <template #c0="{ index: idx }">{{ dailyPageStart + idx + 1 }}</template>
            <template #c1="{ row }">
              <span class="font-medium">{{ formatShortDate(row.period_start) }}<span class="lr-wk">{{ formatWeekday(row.period_start) }}</span></span>
            </template>
            <template #c2="{ row }">{{ formatInt(row.task_count) }}</template>
            <template #c3="{ row }">
              <span :title="row.missing_cut_length_count ? `另有 ${row.missing_cut_length_count} 项任务缺少切割长度` : undefined">
                <i v-if="row.missing_cut_length_count" class="lr-miss-dot" />
                <span>{{ formatLength(row.cut_length_m) }}</span>
              </span>
            </template>
            <template #c4="{ row }">
              <span :title="row.missing_groove_length_count ? `另有 ${row.missing_groove_length_count} 项任务缺少坡口长度` : undefined">
                <i v-if="row.missing_groove_length_count" class="lr-miss-dot" />
                <span>{{ formatLength(row.groove_length_m) }}</span>
              </span>
            </template>
            <template #c5="{ row }">{{ formatDuration(row.work_time_seconds) }}</template>
            <template #summary-c0><span :title="dailyCoverage || undefined"><i v-if="dailyCoverage" class="lr-miss-dot" />汇总</span></template>
            <template #summary-c2>{{ formatInt(total.task_count) }}</template>
            <template #summary-c3>{{ formatLength(total.cut_length_m) }}</template>
            <template #summary-c4>{{ formatLength(total.groove_length_m) }}</template>
            <template #summary-c5>{{ formatDuration(total.work_time_seconds) }}</template>
          </AppReportTable>
          <div class="lr-pager">
            <div class="lr-pg-left">
              <span>第 {{ dailyPageStart + 1 }}–{{ Math.min(dailyPageStart + dailyPageSize, sortedDailyRows.length) }} 条，共 {{ sortedDailyRows.length }} 条</span>
              <PageSizeSelect v-model="dailyPageSize" :options="[5, 10, 20]" />
            </div>
            <AppPagination :page="dailyPage" :page-size="dailyPageSize" :total="sortedDailyRows.length" @page="dailyPage = $event" />
          </div>
        </div>
      </template>
    </section>

    <!-- 卡片 ②：近 12 个月生产统计 -->
    <section class="lr-card" aria-label="近 12 个月生产统计">
      <div class="lr-card-head">
        <div class="lr-card-title">
          <h2>近 12 个月生产统计</h2>
          <span class="lr-card-count">{{ monthlyRangeLabel }}</span>
          <div class="trend-legend" aria-hidden="true">
            <span><i class="teal" />切割长度 (m)</span>
            <span><i class="amber" />坡口长度 (m)</span>
            <span><i class="sky line" />完成任务</span>
          </div>
        </div>
      </div>

      <ReportPanelState v-if="monthlyLoading && !monthlyReport" type="loading" class="min-h-28" title="正在读取近 12 个月趋势…" />
      <ReportPanelState v-else-if="!monthlyReport && error" type="error" class="min-h-28"
        title="近 12 个月趋势读取失败" :message="error" action-label="重新查询" @action="loadDefaultReport()" />
      <ReportPanelState v-else-if="monthlyReport && !monthlyRecords.length" class="min-h-28" title="近 12 个月暂无已完成任务" />
      <template v-else>
        <div class="lr-chart-wrap">
          <div ref="monthlyChartEl" class="lr-chart" role="img" aria-label="近12个月月度趋势图" />
        </div>
        <AppReportTable table-id="leadership-monthly" aria-label="近 12 个月生产统计明细"
          :columns="monthlyColumns" :items="orderedMonthlyRows" :row-key="row => row.period_start"
          :paginate="false" :max-height="null" summary
        >
          <template #header-c3><i class="lr-th-dot teal" />切割长度（米）</template>
          <template #header-c4><i class="lr-th-dot amber" />坡口长度（米）</template>
          <template #c0="{ index: idx }">{{ idx + 1 }}</template>
          <template #c1="{ row }"><span class="font-medium">{{ formatChineseMonth(row.period_start) }}</span></template>
          <template #c2="{ row }">{{ formatInt(row.task_count) }}</template>
          <template #c3="{ row }">
            <span :title="row.missing_cut_length_count ? `另有 ${row.missing_cut_length_count} 项任务缺少切割长度` : undefined">
              <i v-if="row.missing_cut_length_count" class="lr-miss-dot" />
              <span>{{ formatLength(row.cut_length_m) }}</span>
            </span>
          </template>
          <template #c4="{ row }">
            <span :title="row.missing_groove_length_count ? `另有 ${row.missing_groove_length_count} 项任务缺少坡口长度` : undefined">
              <i v-if="row.missing_groove_length_count" class="lr-miss-dot" />
              <span>{{ formatLength(row.groove_length_m) }}</span>
            </span>
          </template>
          <template #c5="{ row }">{{ formatDuration(row.work_time_seconds) }}</template>
          <template #summary-c0><span :title="monthlyCoverage || undefined"><i v-if="monthlyCoverage" class="lr-miss-dot" />汇总</span></template>
          <template #summary-c2>{{ formatInt(monthlyTotal.task_count) }}</template>
          <template #summary-c3>{{ formatLength(monthlyTotal.cut_length_m) }}</template>
          <template #summary-c4>{{ formatLength(monthlyTotal.groove_length_m) }}</template>
          <template #summary-c5>{{ formatDuration(monthlyTotal.work_time_seconds) }}</template>
        </AppReportTable>
        <div v-if="monthlyReport && monthlyReport !== report && !error" class="lr-card-foot">
          <ReportDataStatus
            status-only
            :meta="{ report_data: monthlyReport.meta?.report_data ?? monthlyReport.snapshot }"
          />
        </div>
      </template>
    </section>

    <!-- 卡片 ③：智能分析（MES 研判简报 + 曲线参考） -->
    <AnalysisPanel
      report-type="leadership"
      :report-date="appliedPeriodStart"
      :period-start="defaultMonthlyView ? '' : appliedPeriodStart"
      :period-end="defaultMonthlyView ? '' : appliedPeriodEnd"
      :summary-period-start="monthlyPeriodStart"
      :summary-period-end="monthlyPeriodEnd"
      :ready="analysisReady"
      :data-version="report?.analysis_source_version || ''"
      :summary-data-version="monthlyReport?.analysis_summary_source_version || ''"
      :version-check-enabled="defaultMonthlyView"
      :prefetch-latest="!queryDateRange(route.query)"
      :daily-records="dailyRecords"
      :monthly-records="monthlyRecords"
      :applied-total="total"
      @refresh-report="refreshAnalysisReport"
    />
  </div>
</template>

<style scoped>
.lr-page {
  --lr-card: light-dark(#ffffff, #1c1c1f);
  --lr-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --lr-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --lr-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --lr-fg: light-dark(#111827, #f3f3f5);
  --lr-fg-2: light-dark(#374151, #d4d4d8);
  --lr-fg-3: light-dark(#525866, #9ca3af);
  --lr-teal: var(--rs-teal);
  --lr-teal-text: var(--rs-teal-text);
  --lr-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --lr-teal-hero: light-dark(linear-gradient(135deg, rgb(13 148 136 / .045) 0%, rgb(255 255 255 / 0) 58%), linear-gradient(135deg, rgb(45 212 191 / .06) 0%, rgb(28 28 31 / 0) 60%));
  --lr-amber: var(--rs-amber);
  --lr-amber-text: var(--rs-amber-text);
  --lr-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .13));
  --lr-sky: var(--rs-sky);
  --lr-err-text: light-dark(#be123c, #fda4af);
  --lr-err-soft: light-dark(rgb(225 29 72 / .09), rgb(251 113 133 / .14));
  --lr-shadow-sm: light-dark(0 1px 2px rgb(15 23 42 / .025), 0 1px 2px rgb(0 0 0 / .26));

  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-size: 13.5px;
  color: var(--lr-fg);
  font-variant-numeric: tabular-nums lining-nums;
}

.lr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.lr-head-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.lr-head h1 { margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.02em; color: var(--lr-fg); }
.lr-range-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border-radius: 99px;
  background: var(--lr-slot);
  font-size: 12px;
  color: var(--lr-fg-2);
  font-weight: 500;
}
.lr-range-pill i { width: 6px; height: 6px; border-radius: 99px; background: var(--lr-teal); }

.lr-query-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.lr-export { --control-height: 32px; min-width: 112px; }

/* 1 + 3 产出主卡 */
.lr-kpi-card {
  background-color: var(--lr-card);
  background-image: var(--lr-teal-hero);
  border: 1px solid var(--lr-border);
  border-radius: 14px;
  box-shadow: var(--lr-shadow-sm);
  padding: clamp(18px, 1.45cqi, 26px) clamp(20px, 1.6cqi, 30px);
  display: grid;
  grid-template-columns: minmax(0, 1.32fr) minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: clamp(18px, 1.4cqi, 26px);
}
.lr-kpi-col { display: flex; flex-direction: column; justify-content: space-between; gap: clamp(13px, 1.15cqi, 20px); min-width: 0; }
.lr-kpi-col + .lr-kpi-col { padding-left: clamp(18px, 1.4cqi, 26px); border-left: 1px solid var(--lr-border); }
.lr-kpi-lbl { display: flex; align-items: center; gap: 7px; font-size: clamp(13px, 0.84cqi, 14.5px); color: var(--lr-fg-2); font-weight: 550; white-space: nowrap; }
.lr-sw { width: 7px; height: 7px; border-radius: 2px; flex-shrink: 0; }
.lr-sw.teal { background: var(--lr-teal); }
.lr-sw.amber { background: var(--lr-amber); }
.lr-sw.slate { background: var(--lr-fg-3); border-radius: 99px; }
.lr-sw.sky { background: var(--lr-sky); }

.lr-delta {
  margin-left: auto;
  height: 22px;
  padding: 0 8px;
  border-radius: 99px;
  display: inline-flex;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.lr-delta.up { background: var(--lr-teal-soft); color: var(--lr-teal-text); }
.lr-delta.down { background: var(--lr-err-soft); color: var(--lr-err-text); }
.lr-delta.flat { background: var(--lr-slot); color: var(--lr-fg-2); }

.lr-kpi-val-row { min-height: clamp(34px, 2.5cqi, 46px); display: flex; align-items: baseline; gap: 6px; white-space: nowrap; }
.lr-kpi-hero { font-size: clamp(28px, 2.35cqi, 42px); font-weight: 700; letter-spacing: -0.025em; line-height: 1; color: var(--lr-fg); }
.lr-kpi-val { font-size: clamp(24px, 2cqi, 36px); font-weight: 650; letter-spacing: -0.02em; line-height: 1; color: var(--lr-fg); }
.lr-kpi-hero.muted, .lr-kpi-val.muted { color: var(--lr-fg-3); font-weight: 500; }
.lr-kpi-unit, .lr-unit-sm { font-size: clamp(13px, 0.88cqi, 15px); font-weight: 500; color: var(--lr-fg-3); }
.lr-unit-sm { margin: 0 2px; }
.lr-share {
  font-size: 12px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 99px;
  background: var(--lr-amber-soft);
  color: var(--lr-amber-text);
  margin-left: 2px;
}

.lr-sparks { display: flex; align-items: flex-end; gap: clamp(4px, 0.38cqi, 7px); height: clamp(24px, 2.35cqi, 42px); border-bottom: 1px solid var(--lr-border); padding-bottom: 1px; }
.lr-sparks i { flex: 1; border-radius: 3px 3px 0 0; opacity: .26; }
.lr-sparks.teal i { background: var(--lr-teal); }
.lr-sparks.amber i { background: var(--lr-amber); }
.lr-sparks.slate i { background: var(--lr-fg-3); }
.lr-sparks i.last { opacity: .92; }
.lr-sparks i.empty { opacity: .14; }
.lr-spark-svg { width: 100%; height: clamp(24px, 2.35cqi, 42px); display: block; overflow: visible; }
.lr-spark-line { stroke: var(--lr-sky); }
.lr-spark-dot { fill: var(--lr-card); stroke: var(--lr-sky); }
.lr-spark-base { stroke: var(--lr-border); }

/* 趋势卡片 */
.lr-card {
  background: var(--lr-card);
  border: 1px solid var(--lr-border);
  border-radius: 14px;
  box-shadow: var(--lr-shadow-sm);
  overflow: hidden;
}
.lr-card-head {
  padding: 13px 18px;
  border-bottom: 1px solid var(--lr-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.lr-card-title { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.lr-card-head h2 { margin: 0; font-size: 15px; font-weight: 650; color: var(--lr-fg); letter-spacing: -0.01em; }
.lr-card-count { font-size: 12.5px; color: var(--lr-fg-3); font-weight: 500; }
.lr-chart-wrap { padding: var(--trend-padding); }
.lr-chart { width: 100%; height: var(--trend-height); }

.lr-wk { font-size: 12px; color: var(--lr-fg-3); font-weight: 400; margin-left: 6px; }
.lr-miss-dot { display: inline-block; width: 5.5px; height: 5.5px; border-radius: 99px; background: var(--lr-amber); margin-right: 6px; vertical-align: middle; }

.lr-card-foot { padding: 8px 18px; border-top: 1px solid var(--lr-border); display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }

@container admin-main (min-width: 1520px) {
  .lr-page { gap: 18px; }
  .lr-card-head { padding: 14px 22px; }
}

@media (max-width: 1080px) {
  .lr-kpi-card { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .lr-kpi-col:nth-child(3) { padding-left: 0; border-left: 0; }
  .lr-kpi-col:nth-child(n+3) { padding-top: 12px; border-top: 1px solid var(--lr-border); }
}
</style>
