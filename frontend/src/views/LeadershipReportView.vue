<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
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
  monthlyPeriodEnd, defaultMonthlyView, chartType, report, monthlyReport,
  loading, monthlyLoading, refreshLoading, error, dateQueryDirty,
  routeStateQuery, cancelReportRequest, changeChartType, snapshot, loadReport,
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
  chartType, pageActive, roundNumber, formatLength,
})

useDeviceSwitchQuery('leadership-report', routeStateQuery)

const dailyMode = ref<'both' | 'chart' | 'table'>('both')
const dailySortKey = ref<'date' | 'tasks' | 'cut' | 'groove'>('date')
const dailySortDir = ref<1 | -1>(-1)
const dailyPage = ref(1)
const dailyPageSize = ref(5)

const chartOptions = [
  { value: 'bar_line', label: '柱线' },
  { value: 'bar', label: '柱状' },
  { value: 'line', label: '折线' },
  { value: 'area', label: '面积' },
] as const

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

const dailyMaxCut = computed(() => Math.max(...dailyRecords.value.map(r => r.cut_length_m ?? 0), 1))
const dailyMaxGroove = computed(() => Math.max(...dailyRecords.value.map(r => r.groove_length_m ?? 0), 1))

const orderedMonthlyRows = computed(() => [...monthlyRecords.value].sort((a, b) => b.period_start.localeCompare(a.period_start)))
const monthlyMaxCut = computed(() => Math.max(...monthlyRecords.value.map(r => r.cut_length_m ?? 0), 1))
const monthlyMaxGroove = computed(() => Math.max(...monthlyRecords.value.map(r => r.groove_length_m ?? 0), 1))

function toggleDailySort(key: 'date' | 'tasks' | 'cut' | 'groove') {
  if (dailySortKey.value === key) dailySortDir.value = dailySortDir.value === -1 ? 1 : -1
  else {
    dailySortKey.value = key
    dailySortDir.value = -1
  }
  dailyPage.value = 1
}

function sortArrow(key: 'date' | 'tasks' | 'cut' | 'groove') {
  if (dailySortKey.value !== key) return '↕'
  return dailySortDir.value === -1 ? '↓' : '↑'
}

function barWidth(value: number | null | undefined, max: number) {
  if (value == null || !Number.isFinite(value) || value <= 0 || max <= 0) return '0%'
  return `${Math.min(100, Math.round((value / max) * 100))}%`
}

function lengthCoverage(rows: LeadershipPeriodRecord[]) {
  const cut = rows.reduce((sum, row) => sum + (row.missing_cut_length_count ?? 0), 0)
  const groove = rows.reduce((sum, row) => sum + (row.missing_groove_length_count ?? 0), 0)
  return [cut && `切割长度缺 ${cut} 项`, groove && `坡口长度缺 ${groove} 项`].filter(Boolean).join('，')
}

const dailyCoverage = computed(() => lengthCoverage(dailyRecords.value))
const monthlyCoverage = computed(() => lengthCoverage(monthlyRecords.value))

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
      chart_type: chartType.value,
      summary_period_start: monthlyPeriodStart.value,
      summary_period_end: monthlyPeriodEnd.value,
    },
  }, format)
}

watch(dailyPageSize, () => { dailyPage.value = 1 })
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
watch(chartType, async () => {
  await nextTick()
  renderCharts()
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
        <div class="lr-seg" role="group" aria-label="图表类型">
          <button
            v-for="opt in chartOptions"
            :key="opt.value"
            type="button"
            data-slot="lr-chart-type"
            :class="{ active: chartType === opt.value }"
            @click="changeChartType(opt.value)"
          >
            {{ opt.label }}
          </button>
        </div>
        <button
          type="button"
          data-slot="lr-submit"
          class="lr-btn is-primary"
          :disabled="loading"
          @click="submitQuery"
        >
          {{ loading && (!report || dateQueryDirty) ? '查询中' : dateQueryDirty ? '应用筛选' : report ? '更新报表' : '查询报表' }}
        </button>
        <div class="lr-export">
          <ReportExportMenu :disabled="exportDisabled" :loading="exporting" @select="exportReport" />
        </div>
      </div>
    </header>

    <!-- 反馈与缺项提醒 -->
    <slot />
    <p v-if="dateQueryDirty && (!loading || report)" role="status" class="lr-pending-note">
      {{ report && snapshot.data_as_of ? `草稿区间尚未应用，当前仍显示 ${appliedRangePill}` : '所选区间尚未成功查询' }}
    </p>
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
    <div v-if="dailyCoverage" role="status" class="lr-warn-banner">
      当前区间{{ dailyCoverage }}，长度仅汇总已记录的数据。
    </div>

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
            <path :d="timeSparkPath.d" fill="none" class="lr-spark-line" stroke-width="1.75" stroke-linecap="round" />
            <circle :cx="timeSparkPath.last.x" :cy="timeSparkPath.last.y" r="2.7" class="lr-spark-dot" stroke-width="1.6" />
          </template>
          <line v-else x1="0" y1="20" x2="180" y2="20" class="lr-spark-base" stroke-width="1.5" />
        </svg>
      </div>
    </section>

    <!-- 卡片 ①：区间每日趋势 -->
    <section class="lr-card" aria-label="区间每日趋势">
      <div class="lr-card-head">
        <div class="lr-card-title">
          <h2>生产趋势</h2>
          <span v-if="dailyRecords.length" class="lr-card-count">{{ dailyRecords.length }} 天</span>
          <div class="lr-legend" aria-hidden="true">
            <span><i class="lr-lg-box teal" />切割长度 (m)</span>
            <span><i class="lr-lg-box amber" />坡口长度 (m)</span>
            <span><i class="lr-lg-line" />切割工时 (h)</span>
          </div>
        </div>
        <div class="lr-seg" role="group" aria-label="展示模式">
          <button type="button" data-slot="lr-mode" :class="{ active: dailyMode === 'both' }" @click="dailyMode = 'both'">图 + 表</button>
          <button type="button" data-slot="lr-mode" :class="{ active: dailyMode === 'chart' }" @click="dailyMode = 'chart'">仅图表</button>
          <button type="button" data-slot="lr-mode" :class="{ active: dailyMode === 'table' }" @click="dailyMode = 'table'">仅明细</button>
        </div>
      </div>

      <div v-if="(loading || refreshLoading) && !dailyRecords.length" class="lr-state">正在读取区间生产数据…</div>
      <div v-else-if="error && !snapshot.data_as_of" class="lr-state is-error">
        <span>{{ error }}</span>
        <button type="button" data-slot="lr-retry" class="lr-btn" @click="retryReport">重新查询</button>
      </div>
      <div v-else-if="snapshot.data_as_of && !dailyRecords.length" class="lr-state">所选区间暂无已完成任务</div>
      <template v-else>
        <div v-show="dailyMode !== 'table'" class="lr-chart-wrap">
          <div ref="dailyChartEl" class="lr-chart" role="img" aria-label="区间每日趋势图" />
        </div>
        <div v-show="dailyMode !== 'chart'" class="lr-tbl-wrap">
          <table class="lr-dt" aria-label="每日生产明细">
            <colgroup>
              <col style="width: 60px" />
              <col style="width: 19%" />
              <col style="width: 10%" />
              <col style="width: 24%" />
              <col style="width: 24%" />
              <col />
            </colgroup>
            <thead>
              <tr>
                <th class="idx">序号</th>
                <th class="sortable" :class="{ sorted: dailySortKey === 'date' }" @click="toggleDailySort('date')">日期 {{ sortArrow('date') }}</th>
                <th class="num sortable" :class="{ sorted: dailySortKey === 'tasks' }" @click="toggleDailySort('tasks')">任务数 {{ sortArrow('tasks') }}</th>
                <th class="num sortable" :class="{ sorted: dailySortKey === 'cut' }" @click="toggleDailySort('cut')"><i class="lr-th-dot teal" />切割长度（米） {{ sortArrow('cut') }}</th>
                <th class="num sortable" :class="{ sorted: dailySortKey === 'groove' }" @click="toggleDailySort('groove')"><i class="lr-th-dot amber" />坡口长度（米） {{ sortArrow('groove') }}</th>
                <th class="num">切割时长</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, idx) in pagedDailyRows" :key="row.period_start">
                <td class="idx">{{ dailyPageStart + idx + 1 }}</td>
                <td class="primary">{{ formatShortDate(row.period_start) }}<span class="lr-wk">{{ formatWeekday(row.period_start) }}</span></td>
                <td class="num">{{ formatInt(row.task_count) }}</td>
                <td class="num strong">
                  <span class="lr-bar-cell" :title="row.missing_cut_length_count ? `另有 ${row.missing_cut_length_count} 项任务缺少切割长度` : undefined">
                    <i v-if="row.missing_cut_length_count" class="lr-miss-dot" />
                    <span class="lr-mini-bar teal"><i :style="{ width: barWidth(row.cut_length_m, dailyMaxCut) }" /></span>
                    <span>{{ formatLength(row.cut_length_m) }}</span>
                  </span>
                </td>
                <td class="num">
                  <span class="lr-bar-cell" :title="row.missing_groove_length_count ? `另有 ${row.missing_groove_length_count} 项任务缺少坡口长度` : undefined">
                    <i v-if="row.missing_groove_length_count" class="lr-miss-dot" />
                    <span class="lr-mini-bar amber"><i :style="{ width: barWidth(row.groove_length_m, dailyMaxGroove) }" /></span>
                    <span>{{ formatLength(row.groove_length_m) }}</span>
                  </span>
                </td>
                <td class="num">{{ formatDuration(row.work_time_seconds) }}</td>
              </tr>
            </tbody>
            <tfoot>
              <tr>
                <td colspan="2" class="fl">汇总</td>
                <td class="num">{{ formatInt(total.task_count) }}</td>
                <td class="num">{{ formatLength(total.cut_length_m) }}</td>
                <td class="num">{{ formatLength(total.groove_length_m) }}</td>
                <td class="num">{{ formatDuration(total.work_time_seconds) }}</td>
              </tr>
            </tfoot>
          </table>
          <div class="lr-pager">
            <div class="lr-pg-left">
              <span>第 {{ dailyPageStart + 1 }}–{{ Math.min(dailyPageStart + dailyPageSize, sortedDailyRows.length) }} 条，共 {{ sortedDailyRows.length }} 条</span>
              <select v-model.number="dailyPageSize" class="lr-pg-size" aria-label="每页条数">
                <option :value="5">5 条 / 页</option>
                <option :value="10">10 条 / 页</option>
                <option :value="20">20 条 / 页</option>
              </select>
            </div>
            <div class="lr-pg-nav">
              <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="dailyPage <= 1" aria-label="上一页" @click="dailyPage--">‹</button>
              <button
                v-for="p in dailyTotalPages"
                :key="p"
                type="button"
                data-slot="lr-page"
                class="lr-pg-btn"
                :class="{ active: p === dailyPage }"
                @click="dailyPage = p"
              >
                {{ p }}
              </button>
              <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="dailyPage >= dailyTotalPages" aria-label="下一页" @click="dailyPage++">›</button>
            </div>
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
          <div class="lr-legend" aria-hidden="true">
            <span><i class="lr-lg-box teal" />切割长度 (m)</span>
            <span><i class="lr-lg-box amber" />坡口长度 (m)</span>
            <span><i class="lr-lg-line" />完成任务</span>
          </div>
        </div>
      </div>

      <div v-if="monthlyLoading && !monthlyReport" class="lr-state">正在读取近 12 个月趋势…</div>
      <div v-else-if="!monthlyReport && error" class="lr-state is-error">
        <span>{{ error }}</span>
        <button type="button" data-slot="lr-retry" class="lr-btn" @click="loadDefaultReport()">重新查询</button>
      </div>
      <div v-else-if="monthlyReport && !monthlyRecords.length" class="lr-state">近 12 个月暂无已完成任务</div>
      <template v-else>
        <div class="lr-chart-wrap">
          <div ref="monthlyChartEl" class="lr-chart" role="img" aria-label="近12个月月度趋势图" />
        </div>
        <div class="lr-tbl-wrap">
          <table class="lr-dt" aria-label="近 12 个月生产统计明细">
            <colgroup>
              <col style="width: 60px" />
              <col style="width: 19%" />
              <col style="width: 10%" />
              <col style="width: 24%" />
              <col style="width: 24%" />
              <col />
            </colgroup>
            <thead>
              <tr>
                <th class="idx">序号</th>
                <th>月份</th>
                <th class="num">任务数</th>
                <th class="num"><i class="lr-th-dot teal" />切割长度（米）</th>
                <th class="num"><i class="lr-th-dot amber" />坡口长度（米）</th>
                <th class="num">切割时长</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, idx) in orderedMonthlyRows" :key="row.period_start">
                <td class="idx">{{ idx + 1 }}</td>
                <td class="primary">{{ formatChineseMonth(row.period_start) }}</td>
                <td class="num">{{ formatInt(row.task_count) }}</td>
                <td class="num strong">
                  <span class="lr-bar-cell" :title="row.missing_cut_length_count ? `另有 ${row.missing_cut_length_count} 项任务缺少切割长度` : undefined">
                    <i v-if="row.missing_cut_length_count" class="lr-miss-dot" />
                    <span class="lr-mini-bar teal"><i :style="{ width: barWidth(row.cut_length_m, monthlyMaxCut) }" /></span>
                    <span>{{ formatLength(row.cut_length_m) }}</span>
                  </span>
                </td>
                <td class="num">
                  <span class="lr-bar-cell" :title="row.missing_groove_length_count ? `另有 ${row.missing_groove_length_count} 项任务缺少坡口长度` : undefined">
                    <i v-if="row.missing_groove_length_count" class="lr-miss-dot" />
                    <span class="lr-mini-bar amber"><i :style="{ width: barWidth(row.groove_length_m, monthlyMaxGroove) }" /></span>
                    <span>{{ formatLength(row.groove_length_m) }}</span>
                  </span>
                </td>
                <td class="num">{{ formatDuration(row.work_time_seconds) }}</td>
              </tr>
            </tbody>
            <tfoot>
              <tr>
                <td colspan="2" class="fl">汇总</td>
                <td class="num">{{ formatInt(monthlyTotal.task_count) }}</td>
                <td class="num">{{ formatLength(monthlyTotal.cut_length_m) }}</td>
                <td class="num">{{ formatLength(monthlyTotal.groove_length_m) }}</td>
                <td class="num">{{ formatDuration(monthlyTotal.work_time_seconds) }}</td>
              </tr>
            </tfoot>
          </table>
        </div>
        <div v-if="monthlyCoverage || (monthlyReport && monthlyReport !== report && !error)" class="lr-card-foot">
          <p v-if="monthlyCoverage" class="lr-foot-note">近 12 个月{{ monthlyCoverage }}，长度仅汇总已记录的数据。补齐源数据后可刷新核对。</p>
          <ReportDataStatus
            v-if="monthlyReport && monthlyReport !== report && !error"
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
      :applied-total="total"
      @refresh-report="refreshAnalysisReport"
    />
  </div>
</template>

<style scoped>
.lr-page {
  --lr-card: light-dark(#ffffff, #1c1c1f);
  --lr-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --lr-tfoot: light-dark(#f9fafb, #222226);
  --lr-hover: light-dark(rgb(15 23 42 / .03), rgb(255 255 255 / .04));
  --lr-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --lr-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --lr-fg: light-dark(#111827, #f3f3f5);
  --lr-fg-2: light-dark(#374151, #d4d4d8);
  --lr-fg-3: light-dark(#525866, #9ca3af);
  --lr-teal: light-dark(#0d9488, #2dd4bf);
  --lr-teal-text: light-dark(#0f766e, #5eead4);
  --lr-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --lr-teal-hero: light-dark(linear-gradient(135deg, rgb(13 148 136 / .045) 0%, rgb(255 255 255 / 0) 58%), linear-gradient(135deg, rgb(45 212 191 / .06) 0%, rgb(28 28 31 / 0) 60%));
  --lr-amber: light-dark(#d97706, #f59e0b);
  --lr-amber-text: light-dark(#b45309, #fbbf24);
  --lr-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .13));
  --lr-amber-border: light-dark(rgb(217 119 6 / .24), rgb(245 176 65 / .26));
  --lr-sky: light-dark(#0ea5e9, #38bdf8);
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
.lr-seg { display: inline-flex; align-items: center; padding: 2px; border-radius: 8px; background: var(--lr-slot); gap: 1px; height: 30px; }
.lr-seg button {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--lr-fg-2);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  height: 26px;
  padding: 0 9px;
  border-radius: 6px;
  cursor: pointer;
  white-space: nowrap;
}
.lr-seg button:hover { color: var(--lr-fg); }
.lr-seg button.active { background: var(--lr-card); color: var(--lr-fg); font-weight: 600; box-shadow: var(--lr-shadow-sm); }

.lr-btn {
  appearance: none;
  border: 1px solid var(--lr-border-strong);
  background: var(--lr-card);
  color: var(--lr-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  height: 30px;
  padding: 0 12px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  white-space: nowrap;
}
.lr-btn:hover:not(:disabled) { background: var(--lr-hover); }
.lr-btn.is-primary { background: var(--lr-fg); border-color: var(--lr-fg); color: light-dark(#ffffff, #141416); }
.lr-btn.is-primary:hover:not(:disabled) { opacity: .88; }
.lr-btn:disabled { opacity: .5; cursor: not-allowed; }
.lr-export { --control-height: 30px; min-width: 112px; }

.lr-pending-note { margin: 0; font-size: 12px; color: var(--lr-amber-text); font-weight: 550; }
.lr-warn-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-radius: 8px;
  font-size: 12px;
  background: var(--lr-amber-soft);
  border: 1px solid var(--lr-amber-border);
  color: var(--lr-amber-text);
}

/* 1 + 3 产出主卡 */
.lr-kpi-card {
  background-color: var(--lr-card);
  background-image: var(--lr-teal-hero);
  border: 1px solid var(--lr-border);
  border-radius: 14px;
  box-shadow: var(--lr-shadow-sm);
  padding: 18px 20px;
  display: grid;
  grid-template-columns: minmax(0, 1.32fr) minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: 18px;
}
.lr-kpi-col { display: flex; flex-direction: column; justify-content: space-between; gap: 13px; min-width: 0; }
.lr-kpi-col + .lr-kpi-col { padding-left: 18px; border-left: 1px solid var(--lr-border); }
.lr-kpi-lbl { display: flex; align-items: center; gap: 7px; font-size: 13px; color: var(--lr-fg-2); font-weight: 550; white-space: nowrap; }
.lr-sw { width: 7px; height: 7px; border-radius: 2px; flex-shrink: 0; }
.lr-sw.teal { background: var(--lr-teal); }
.lr-sw.amber { background: var(--lr-amber); }
.lr-sw.slate { background: var(--lr-fg-3); border-radius: 99px; }
.lr-sw.sky { background: var(--lr-sky); }

.lr-delta {
  margin-left: auto;
  height: 21px;
  padding: 0 7px;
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

.lr-kpi-val-row { height: 34px; display: flex; align-items: baseline; gap: 5px; white-space: nowrap; }
.lr-kpi-hero { font-size: 28px; font-weight: 700; letter-spacing: -0.025em; line-height: 1; color: var(--lr-fg); }
.lr-kpi-val { font-size: 24px; font-weight: 650; letter-spacing: -0.02em; line-height: 1; color: var(--lr-fg); }
.lr-kpi-hero.muted, .lr-kpi-val.muted { color: var(--lr-fg-3); font-weight: 500; }
.lr-kpi-unit, .lr-unit-sm { font-size: 13px; font-weight: 500; color: var(--lr-fg-3); }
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

.lr-sparks { display: flex; align-items: flex-end; gap: 4px; height: 24px; border-bottom: 1px solid var(--lr-border); padding-bottom: 1px; }
.lr-sparks i { flex: 1; border-radius: 2.5px 2.5px 0 0; opacity: .26; }
.lr-sparks.teal i { background: var(--lr-teal); }
.lr-sparks.amber i { background: var(--lr-amber); }
.lr-sparks.slate i { background: var(--lr-fg-3); }
.lr-sparks i.last { opacity: .92; }
.lr-sparks i.empty { opacity: .14; }
.lr-spark-svg { width: 100%; height: 24px; display: block; overflow: visible; }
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
.lr-legend { display: inline-flex; align-items: center; gap: 14px; font-size: 12px; color: var(--lr-fg-2); font-weight: 500; }
.lr-legend span { display: inline-flex; align-items: center; gap: 5px; }
.lr-lg-box { width: 7px; height: 7px; border-radius: 2px; }
.lr-lg-box.teal { background: var(--lr-teal); opacity: .78; }
.lr-lg-box.amber { background: var(--lr-amber); opacity: .82; }
.lr-lg-line { width: 12px; height: 2px; border-radius: 99px; background: var(--lr-sky); }

.lr-chart-wrap { padding: 14px 16px 8px; }
.lr-chart { width: 100%; height: 246px; }
.lr-state { padding: 48px 20px; text-align: center; color: var(--lr-fg-3); font-size: 13px; display: flex; align-items: center; justify-content: center; gap: 12px; }
.lr-state.is-error { color: var(--lr-err-text); }

/* 表格 */
.lr-tbl-wrap { border-top: 1px solid var(--lr-border); overflow-x: auto; }
.lr-dt {
  width: 100%;
  min-width: 680px;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  font-size: 13px;
}
.lr-dt thead th {
  padding: 10px 14px;
  border-bottom: 1px solid var(--lr-border);
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--lr-fg-2);
  white-space: nowrap;
  background: var(--lr-tfoot);
  user-select: none;
}
.lr-dt th.num, .lr-dt td.num { text-align: right; }
.lr-dt th.idx, .lr-dt td.idx { text-align: center; padding-left: 14px; padding-right: 8px; color: var(--lr-fg-3); }
.lr-dt td.idx { font-size: 12.5px; }
.lr-dt th.sortable { cursor: pointer; }
.lr-dt th.sortable:hover, .lr-dt th.sorted { color: var(--lr-fg); }
.lr-dt th:first-child:not(.idx), .lr-dt td:first-child:not(.idx) { padding-left: 18px; }
.lr-dt th:last-child, .lr-dt td:last-child { padding-right: 18px; }
.lr-dt tbody td {
  height: 42px;
  padding: 0 14px;
  border-bottom: 1px solid var(--lr-border);
  color: var(--lr-fg-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.lr-dt tbody tr:last-child td { border-bottom: 0; }
.lr-dt tbody tr:hover td { background: var(--lr-hover); }
.lr-dt td.primary { color: var(--lr-fg); font-weight: 600; }
.lr-dt td.strong { color: var(--lr-fg); font-weight: 650; }
.lr-dt tfoot td {
  height: 40px;
  padding: 0 14px;
  border-top: 1px solid var(--lr-border-strong);
  background: var(--lr-tfoot);
  font-size: 13px;
  font-weight: 650;
  color: var(--lr-fg);
}
.lr-dt tfoot td.fl { color: var(--lr-fg); font-weight: 600; }
.lr-wk { font-size: 12px; color: var(--lr-fg-3); font-weight: 400; margin-left: 6px; }
.lr-bar-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.lr-bar-cell > span:last-child { min-width: 62px; text-align: right; }
.lr-mini-bar { width: 42px; height: 4.5px; border-radius: 99px; background: var(--lr-slot); overflow: hidden; flex-shrink: 0; }
.lr-mini-bar i { display: block; height: 100%; border-radius: 99px; }
.lr-mini-bar.teal i { background: var(--lr-teal); }
.lr-mini-bar.amber i { background: var(--lr-amber); }
.lr-miss-dot { display: inline-block; width: 5.5px; height: 5.5px; border-radius: 99px; background: var(--lr-amber); flex-shrink: 0; }
.lr-th-dot { display: inline-block; width: 6px; height: 6px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
.lr-th-dot.teal { background: var(--lr-teal); }
.lr-th-dot.amber { background: var(--lr-amber); }

.lr-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 18px;
  border-top: 1px solid var(--lr-border);
  font-size: 12px;
  color: var(--lr-fg-3);
}
.lr-pg-left { display: flex; align-items: center; gap: 8px; }
.lr-pg-size {
  height: 24px;
  padding: 0 6px;
  border-radius: 6px;
  border: 1px solid var(--lr-border);
  background: var(--lr-card);
  color: var(--lr-fg);
  font: inherit;
  font-size: 12px;
}
.lr-pg-nav { display: flex; gap: 3px; }
.lr-pg-btn {
  appearance: none;
  border: 1px solid transparent;
  background: transparent;
  color: var(--lr-fg-2);
  font: inherit;
  font-size: 12px;
  min-width: 26px;
  height: 26px;
  padding: 0 6px;
  border-radius: 6px;
  cursor: pointer;
}
.lr-pg-btn:hover:not(:disabled) { background: var(--lr-hover); color: var(--lr-fg); }
.lr-pg-btn.active { background: var(--lr-slot); border-color: var(--lr-border); color: var(--lr-fg); font-weight: 600; }
.lr-pg-btn:disabled { opacity: .35; cursor: not-allowed; }

.lr-card-foot { padding: 8px 18px; border-top: 1px solid var(--lr-border); display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.lr-foot-note { margin: 0; font-size: 12px; color: var(--lr-fg-3); }

@media (max-width: 1080px) {
  .lr-kpi-card { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .lr-kpi-col:nth-child(3) { padding-left: 0; border-left: 0; }
  .lr-kpi-col:nth-child(n+3) { padding-top: 12px; border-top: 1px solid var(--lr-border); }
}
</style>
