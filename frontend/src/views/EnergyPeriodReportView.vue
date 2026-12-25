<script setup lang="ts">
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import StatusBadge from '@/components/common/StatusBadge.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import AppPagination from '@/components/common/AppPagination.vue'
import PageSizeSelect from '@/components/common/PageSizeSelect.vue'
import { Button } from '@/components/ui/button'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useEnergyReportQuery } from '../composables/useEnergyReportQuery'
import { useEnergyReportData } from '../composables/useEnergyReportData'
import { useEnergyReportCharts } from '../composables/useEnergyReportCharts'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import EnergyReading from '@/components/reports/EnergyReading.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import { formatChineseDate, formatChineseDateTime } from '../utils/dateDisplay.ts'
import { queryDateRange } from '../utils/reportRouteState.ts'
import type { ReportCreateRequest } from '../types/reports'
import type { ExportFormat } from '../types/api'
import type { EnergyTask } from '../types/energy'

defineProps<{ exporting?: boolean }>()
const emit = defineEmits<{ export: [payload: ReportCreateRequest, format: ExportFormat] }>()
const route = useRoute()

const {
  anchorDate, periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd,
  summaryPeriodStart, summaryPeriodEnd, taskDay, monthlyReport, loading, summaryLoading, summaryRefreshError,
  error, pageActive, rangeQueryApplied, dateQueryDirty, analysisReady,
  loadRange, retryReport, refreshAnalysisReport,
} = useEnergyReportQuery()

const {
  taskRows, taskChartRows, summaryRows, summaryChartRows, month,
  units, summary, equipmentScopeLabel, energyConnected, configurationError,
  energyCoverage, deviceMetricSeries, format, duration, valueText, summaryPeriod,
} = useEnergyReportData({ taskDay, monthlyReport, summaryPeriodStart, summaryPeriodEnd })

const {
  taskChartEl, monthlyChartEl, renderCharts, disposeCharts,
  startResizeListening, stopResizeListening, chartsMissing,
} = useEnergyReportCharts({
  taskDay, monthlyReport, taskChartRows, summaryChartRows, units, format, pageActive,
})

const dataTab = ref<'tasks' | 'months'>('tasks')
const taskFilter = ref<'all' | 'ok' | 'issue'>('all')
const sortKey = ref<'time' | 'dur' | 'elec' | 'gas'>('time')
const sortDir = ref<1 | -1>(-1)
const taskPage = ref(1)
const taskPageSize = ref(10)
const monthPage = ref(1)
const monthPageSize = 6

const appliedRangeLabel = computed(() => {
  if (!appliedPeriodStart.value || !appliedPeriodEnd.value) return ''
  if (appliedPeriodStart.value === appliedPeriodEnd.value) return formatChineseDate(appliedPeriodStart.value)
  const sameYear = appliedPeriodStart.value.slice(0, 4) === appliedPeriodEnd.value.slice(0, 4)
  return sameYear
    ? `${formatChineseDate(appliedPeriodStart.value)} – ${appliedPeriodEnd.value.slice(5, 7)}月${appliedPeriodEnd.value.slice(8, 10)}日`
    : `${formatChineseDate(appliedPeriodStart.value)} – ${formatChineseDate(appliedPeriodEnd.value)}`
})

const monthRangeLabel = computed(() => {
  if (!summaryPeriodStart.value || !summaryPeriodEnd.value) return '近 12 个月'
  const start = summaryPeriod(summaryPeriodStart.value.slice(0, 7))
  const end = summaryPeriod(summaryPeriodEnd.value.slice(0, 7))
  return `${start} – ${end.slice(5)}`
})

const periodDays = computed(() => {
  if (!appliedPeriodStart.value || !appliedPeriodEnd.value) return 1
  const a = new Date(`${appliedPeriodStart.value}T00:00:00`).getTime()
  const b = new Date(`${appliedPeriodEnd.value}T00:00:00`).getTime()
  if (Number.isNaN(a) || Number.isNaN(b)) return 1
  return Math.max(1, Math.round((b - a) / 86400000) + 1)
})

// Each task has two expected readings. The donut groups whole tasks instead.
const readingCoverage = computed(() => {
  if (!taskDay.value) return '—'
  const { electricity_record_count, gas_record_count, task_count } = taskDay.value.summary
  return `${electricity_record_count + gas_record_count} / ${task_count * 2} 条读数`
})

const coverageStats = computed(() => {
  let both = 0
  let elecOnly = 0
  let gasOnly = 0
  let missing = 0
  for (const row of taskRows.value) {
    const hasE = row.electricity_consumption != null
    const hasG = row.gas_consumption != null
    if (hasE && hasG) both += 1
    else if (hasE) elecOnly += 1
    else if (hasG) gasOnly += 1
    else missing += 1
  }
  const total = taskRows.value.length
  const bothPct = total > 0 ? ((both / total) * 100).toFixed(1) : '0.0'
  return { both, elecOnly, gasOnly, missing, total, bothPct }
})

const donutSegments = computed(() => {
  const { both, elecOnly, gasOnly, missing, total } = coverageStats.value
  const items = [
    { key: 'both', label: '双表齐全', count: both, color: 'var(--eq-teal)' },
    { key: 'elec', label: '仅电表', count: elecOnly, color: 'var(--eq-sky)' },
    { key: 'gas', label: '仅气表', count: gasOnly, color: 'var(--eq-amber)' },
    { key: 'miss', label: '均缺失', count: missing, color: 'var(--eq-slate-bar)' },
  ]
  const radius = 50
  const circ = 2 * Math.PI * radius
  let offset = 0
  const arcs = total > 0
    ? items.filter(item => item.count > 0).map(item => {
        const len = (item.count / total) * circ
        const arc = { ...item, dasharray: `${len.toFixed(2)} ${circ.toFixed(2)}`, dashoffset: (-offset).toFixed(2) }
        offset += len
        return arc
      })
    : []
  return { items, arcs, radius }
})

const unitStats = computed(() => {
  const count = summary.value.task_count ?? 0
  const elecCount = summary.value.electricity_record_count
  const gasCount = summary.value.gas_record_count
  const totalE = summary.value.total_electricity_consumption
  const totalG = summary.value.total_gas_consumption
  const totalSec = summary.value.total_work_time

  return {
    avgElec: totalE != null && elecCount > 0 ? totalE / elecCount : null,
    avgGas: totalG != null && gasCount > 0 ? totalG / gasCount : null,
    elecPerHour: taskDay.value?.summary.electricity_per_work_hour,
    gasPerHour: taskDay.value?.summary.gas_per_work_hour,
    tasksPerDay: count > 0 ? count / periodDays.value : null,
    avgWorkMin: totalSec != null && count > 0 ? Math.round(totalSec / count / 60) : null,
  }
})

function sparkBars(values: (number | null | undefined)[]) {
  const tail = values.slice(-10)
  if (!tail.length) return []
  const positive = tail.filter((v): v is number => v != null && Number.isFinite(v) && v > 0)
  const max = Math.max(...positive, 1)
  return tail.map((value, idx) => ({
    key: `${idx}-${value ?? 'n'}`,
    height: value == null || value <= 0 ? 14 : Math.max(18, Math.round((value / max) * 100)),
  }))
}

function statusOf(row: EnergyTask) {
  if (!energyConnected.value) return { label: '未接入', severity: 'default' } as const
  const hasE = row.electricity_consumption != null
  const hasG = row.gas_consumption != null
  if (hasE && hasG) return { label: '齐全', severity: 'success' } as const
  if (hasE) return { label: '缺气表', severity: 'warning' } as const
  if (hasG) return { label: '缺电表', severity: 'warning' } as const
  return { label: '缺失', severity: 'default' } as const
}

function compactStartTime(value: string | null | undefined) {
  if (!value) return '--'
  const match = value.match(/(\d{2}-\d{2})[T\s](\d{2}:\d{2})/)
  return match ? `${match[1]} ${match[2]}` : formatChineseDateTime(value)
}

const filteredTasks = computed(() => {
  const list = taskRows.value.filter(row => {
    if (!energyConnected.value || taskFilter.value === 'all') return true
    const ok = row.electricity_consumption != null && row.gas_consumption != null
    return taskFilter.value === 'ok' ? ok : !ok
  })
  return [...list].sort((a, b) => {
    const val = (row: EnergyTask): string | number => {
      if (sortKey.value === 'time') return String(row.production_time || '')
      if (sortKey.value === 'dur') return row.work_time ?? -1
      if (sortKey.value === 'elec') return row.electricity_consumption ?? -1
      return row.gas_consumption ?? -1
    }
    const av = val(a)
    const bv = val(b)
    if (av === bv) return 0
    return (av > bv ? 1 : -1) * sortDir.value
  })
})

const taskTotalPages = computed(() => Math.max(1, Math.ceil(filteredTasks.value.length / taskPageSize.value)))
const taskPageStart = computed(() => (Math.min(taskPage.value, taskTotalPages.value) - 1) * taskPageSize.value)
const pagedTasks = computed(() => filteredTasks.value.slice(taskPageStart.value, taskPageStart.value + taskPageSize.value))

const monthTotalPages = computed(() => Math.max(1, Math.ceil(summaryRows.value.length / monthPageSize)))
const monthPageStart = computed(() => (Math.min(monthPage.value, monthTotalPages.value) - 1) * monthPageSize)
const pagedMonths = computed(() => summaryRows.value.slice(monthPageStart.value, monthPageStart.value + monthPageSize))

const okTaskCount = computed(() => coverageStats.value.both)
const issueTaskCount = computed(() => Math.max(0, coverageStats.value.total - coverageStats.value.both))

function toggleSort(key: 'time' | 'dur' | 'elec' | 'gas') {
  if (sortKey.value === key) sortDir.value = sortDir.value === -1 ? 1 : -1
  else {
    sortKey.value = key
    sortDir.value = -1
  }
  taskPage.value = 1
}

watch([appliedPeriodStart, appliedPeriodEnd, taskFilter, taskPageSize], () => { taskPage.value = 1 })
watch(() => filteredTasks.value.length, () => {
  if (taskPage.value > taskTotalPages.value) taskPage.value = taskTotalPages.value
})

function exportReport(formatType: ExportFormat = 'html') {
  if (!taskDay.value || loading.value) return
  emit('export', {
    report_type: 'equipment',
    report_date: appliedPeriodStart.value,
    period_start: appliedPeriodStart.value,
    period_end: appliedPeriodEnd.value,
    project_code: null,
    ship_no: null,
    parameters: {
      chart_type: 'bar',
      summary_period_start: summaryPeriodStart.value,
      summary_period_end: summaryPeriodEnd.value,
    },
  }, formatType)
}

function submitQuery() {
  if (taskDay.value && !dateQueryDirty.value) refreshAnalysisReport().catch(() => {})
  else loadRange().catch(() => {})
}

watch([taskDay, monthlyReport], ([day, mon], [oldDay, oldMon]) => {
  const unitsChanged = day?.units.electricity !== oldDay?.units.electricity || day?.units.gas !== oldDay?.units.gas
  renderCharts({
    task: day !== oldDay,
    summary: unitsChanged || mon !== oldMon,
  })
}, { flush: 'post' })

watch(dataTab, async tab => {
  if (tab === 'months') {
    await nextTick()
    renderCharts({ task: false, summary: true })
  }
})

onActivated(async () => {
  await nextTick()
  if (!pageActive.value) return
  startResizeListening()
  if (chartsMissing()) renderCharts()
})
onDeactivated(stopResizeListening)
onBeforeUnmount(() => { stopResizeListening(); disposeCharts() })

const taskColumns = computed(() => [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '工程号', ...columnWidths.code },
  { key: 'c2', title: '船名', ...columnWidths.name },
  { key: 'c3', title: '分段名', ...columnWidths.code },
  { key: 'c4', title: '任务开始', ...columnWidths.shortTime, sort: { direction: sortKey.value === 'time' ? sortDir.value : undefined, toggle: () => toggleSort('time') } },
  { key: 'c5', title: '切割时长', ...columnWidths.metric, align: 'right', sort: { direction: sortKey.value === 'dur' ? sortDir.value : undefined, toggle: () => toggleSort('dur') } },
  { key: 'c6', title: `电耗（${units.value.electricity}）`, ...columnWidths.length, align: 'right', sort: { direction: sortKey.value === 'elec' ? sortDir.value : undefined, toggle: () => toggleSort('elec') } },
  { key: 'c7', title: `气耗（${units.value.gas}）`, ...columnWidths.length, align: 'right', sort: { direction: sortKey.value === 'gas' ? sortDir.value : undefined, toggle: () => toggleSort('gas') } },
  { key: 'c8', title: '匹配状态', min: 128, max: 128, grow: 0 },
] as const)

const monthlyColumns = computed(() => [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '月份', ...columnWidths.month },
  { key: 'c2', title: '任务数', ...columnWidths.metric, align: 'right' },
  { key: 'c3', title: '切割时长', ...columnWidths.metric, align: 'right' },
  { key: 'c4', title: `电耗（${units.value.electricity}）`, ...columnWidths.length, align: 'right' },
  { key: 'c5', title: `气耗（${units.value.gas}）`, ...columnWidths.length, align: 'right' },
] as const)
</script>

<template>
  <div class="eq-page">
    <!-- 开放式页头 -->
    <header class="eq-hero">
      <div class="eq-hero-left">
        <h1>设备报表</h1>
        <span v-if="equipmentScopeLabel" class="eq-scope-chip">{{ equipmentScopeLabel }}</span>
        <span v-if="appliedRangeLabel" class="eq-range-pill">{{ appliedRangeLabel }}</span>
      </div>
      <div class="eq-query-bar">
        <DualDateRangePicker
          v-model:start-date="periodStart"
          v-model:end-date="periodEnd"
          :anchor-date="anchorDate"
          :max-days="31"
          :disabled="loading"
          aria-label="设备报表日期区间"
          @validation-error="error = $event"
        />
        <Button size="sm"
          type="button"
          data-slot="eq-submit"
          :disabled="loading"
          @click="submitQuery"
        >
          {{ loading ? '更新中…' : '更新报表' }}
        </Button>
        <div class="eq-export">
          <ReportExportMenu :disabled="loading || !taskDay" :loading="exporting" @select="exportReport" />
        </div>
      </div>
    </header>

    <ReportFeedback
      v-if="error && (taskDay || monthlyReport)"
      type="error"
      title="设备报表更新失败"
      :message="error"
      action-label="重新查询"
      dismissible
      @action="retryReport"
      @dismiss="error = ''"
    />
    <FeedbackAlert v-else-if="taskDay && !energyConnected" severity="warning" class="py-2">
      能耗数据源暂未接入，电耗与气耗保留为空状态，任务数与切割时长仍正常统计。
    </FeedbackAlert>
    <ReportDataStatus v-else status-only :meta="taskDay?.meta" />

    <!-- ① 5 列水平细线指标带（仪器仪表风格，区别于 1+2×2 Bento） -->
    <section class="eq-kpi-strip" aria-label="设备区间汇总" :aria-busy="loading">
      <div class="eq-strip-cell c-teal">
        <div class="eq-strip-top">
          <span class="eq-strip-lbl">累计电耗</span>
          <span class="eq-strip-meta">{{ unitStats.avgElec != null ? `${format(unitStats.avgElec)}/项` : '—' }}</span>
        </div>
        <div class="eq-strip-val">
          <strong>{{ format(summary.total_electricity_consumption) }}</strong>
          <small v-if="energyConnected">{{ units.electricity }}</small>
        </div>
        <div class="eq-strip-foot">
          <span>{{ energyConnected ? `${summary.electricity_record_count} 项已匹配` : '待接入电表' }}</span>
          <span class="eq-mini-bars" aria-hidden="true">
            <i v-for="bar in sparkBars(deviceMetricSeries.electricity)" :key="bar.key" :style="{ height: `${bar.height}%` }" />
          </span>
        </div>
      </div>

      <div class="eq-strip-cell c-amber">
        <div class="eq-strip-top">
          <span class="eq-strip-lbl">累计气耗</span>
          <span class="eq-strip-meta">{{ unitStats.avgGas != null ? `${format(unitStats.avgGas)}/项` : '—' }}</span>
        </div>
        <div class="eq-strip-val">
          <strong>{{ format(summary.total_gas_consumption) }}</strong>
          <small v-if="energyConnected">{{ units.gas }}</small>
        </div>
        <div class="eq-strip-foot">
          <span>{{ energyConnected ? `${summary.gas_record_count} 项已匹配` : '待接入气表' }}</span>
          <span class="eq-mini-bars amber" aria-hidden="true">
            <i v-for="bar in sparkBars(deviceMetricSeries.gas)" :key="bar.key" :style="{ height: `${bar.height}%` }" />
          </span>
        </div>
      </div>

      <div class="eq-strip-cell c-sky">
        <div class="eq-strip-top">
          <span class="eq-strip-lbl">能耗覆盖率</span>
          <span class="eq-strip-meta">{{ !energyConnected ? '未接入' : configurationError ? '异常' : '电表与气表' }}</span>
        </div>
        <div class="eq-strip-val">
          <strong>{{ taskDay ? (energyCoverage ?? '--') : '--' }}</strong>
          <small>%</small>
        </div>
        <div class="eq-strip-foot">
          <span>{{ energyConnected ? readingCoverage : '待接入能管' }}</span>
          <span class="eq-mini-bars sky" aria-hidden="true">
            <i v-for="bar in sparkBars(deviceMetricSeries.coverage)" :key="bar.key" :style="{ height: `${bar.height}%` }" />
          </span>
        </div>
      </div>

      <div class="eq-strip-cell">
        <div class="eq-strip-top">
          <span class="eq-strip-lbl">任务数量</span>
          <span class="eq-strip-meta">{{ periodDays }} 天</span>
        </div>
        <div class="eq-strip-val">
          <strong>{{ taskDay ? (summary.task_count ?? '--') : '--' }}</strong>
          <small>项</small>
        </div>
        <div class="eq-strip-foot">
          <span>{{ unitStats.tasksPerDay != null ? `日均 ${format(unitStats.tasksPerDay)} 项` : equipmentScopeLabel }}</span>
          <span class="eq-mini-bars neutral" aria-hidden="true">
            <i v-for="bar in sparkBars(deviceMetricSeries.tasks)" :key="bar.key" :style="{ height: `${bar.height}%` }" />
          </span>
        </div>
      </div>

      <div class="eq-strip-cell">
        <div class="eq-strip-top">
          <span class="eq-strip-lbl">累计切割时长</span>
          <span class="eq-strip-meta">{{ unitStats.avgWorkMin != null ? `${unitStats.avgWorkMin} 分/项` : '—' }}</span>
        </div>
        <div class="eq-strip-val">
          <strong>{{ duration(summary.total_work_time) }}</strong>
        </div>
        <div class="eq-strip-foot">
          <span>{{ equipmentScopeLabel }}</span>
          <span class="eq-mini-bars neutral" aria-hidden="true">
            <i v-for="bar in sparkBars(deviceMetricSeries.workTime)" :key="bar.key" :style="{ height: `${bar.height}%` }" />
          </span>
        </div>
      </div>
    </section>

    <!-- ② 非对称双栏：左主能耗趋势 + 右电/气表覆盖环诊断（无 TOP 5） -->
    <section class="eq-workspace">
      <article class="eq-panel">
        <header class="eq-panel-head">
          <div class="eq-panel-title">
            <h2>任务能耗趋势</h2>
            <span class="eq-panel-sub">近 {{ Math.min(taskRows.length, 50) }} 项按时间序列</span>
          </div>
          <div class="trend-legend" aria-hidden="true">
            <span><i class="teal" />电耗 ({{ units.electricity }})</span>
            <span><i class="amber" />气耗 ({{ units.gas }})</span>
          </div>
        </header>
        <ReportPanelState v-if="loading && !taskDay" type="loading" class="min-h-[180px]" title="正在读取任务能耗…" />
        <ReportPanelState v-else-if="error && !taskDay" type="error" class="min-h-[180px]"
          title="任务能耗读取失败" :message="error" action-label="重试" @action="retryReport" />
        <ReportPanelState v-else-if="!taskChartRows.length" class="min-h-[180px]" title="所选区间暂无任务" />
        <div v-else ref="taskChartEl" class="eq-chart" role="img" aria-label="区间任务电耗与气耗趋势图" />
      </article>

      <aside class="eq-panel">
        <header class="eq-panel-head">
          <h2>电 / 气表覆盖诊断</h2>
          <span class="eq-panel-sub">{{ coverageStats.total }} 项任务</span>
        </header>
        <div class="eq-diag-body">
          <div class="eq-donut-wrap">
            <svg class="eq-donut-svg" viewBox="0 0 132 132" role="img" :aria-label="`双表齐全率 ${coverageStats.bothPct}%`">
              <circle cx="66" cy="66" :r="donutSegments.radius" fill="none" class="eq-donut-track" stroke-width="14" />
              <circle
                v-for="arc in donutSegments.arcs"
                :key="arc.key"
                cx="66"
                cy="66"
                :r="donutSegments.radius"
                fill="none"
                :stroke="arc.color"
                stroke-width="14"
                :stroke-dasharray="arc.dasharray"
                :stroke-dashoffset="arc.dashoffset"
                transform="rotate(-90 66 66)"
              />
              <text x="66" y="64" text-anchor="middle" class="eq-donut-val">
                {{ energyConnected ? `${coverageStats.bothPct}%` : '0%' }}
              </text>
              <text x="66" y="81" text-anchor="middle" class="eq-donut-sub">
                {{ energyConnected ? '双表齐全' : '暂未接入' }}
              </text>
            </svg>
            <div class="eq-donut-legend">
              <div v-for="item in donutSegments.items" :key="item.key" class="eq-cov-item">
                <span class="eq-cov-name"><i :style="{ background: item.color }" />{{ item.label }}</span>
                <span class="eq-cov-val">{{ item.count }}<small>项</small></span>
              </div>
            </div>
          </div>

          <div class="eq-stat-grid">
            <div class="eq-stat-cell">
              <span>均电耗</span>
              <strong>{{ unitStats.avgElec != null ? format(unitStats.avgElec) : '—' }}<small v-if="unitStats.avgElec != null">{{ units.electricity }}/项</small></strong>
            </div>
            <div class="eq-stat-cell">
              <span>均气耗</span>
              <strong>{{ unitStats.avgGas != null ? format(unitStats.avgGas) : '—' }}<small v-if="unitStats.avgGas != null">{{ units.gas }}/项</small></strong>
            </div>
            <div class="eq-stat-cell">
              <span>单位工时电耗</span>
              <strong>{{ unitStats.elecPerHour != null ? format(unitStats.elecPerHour) : '—' }}<small v-if="unitStats.elecPerHour != null">{{ units.electricity }}/h</small></strong>
            </div>
            <div class="eq-stat-cell">
              <span>单位工时气耗</span>
              <strong>{{ unitStats.gasPerHour != null ? format(unitStats.gasPerHour) : '—' }}<small v-if="unitStats.gasPerHour != null">{{ units.gas }}/h</small></strong>
            </div>
          </div>
        </div>
      </aside>
    </section>

    <!-- ③ 单卡片双 Tab 数据台 -->
    <Tabs as="section" v-model="dataTab" :unmount-on-hide="false" activation-mode="manual" class="min-w-0 gap-0 eq-panel">
      <div class="rs-tab-bar">
        <TabsList aria-label="报表明细与月度统计">
          <TabsTrigger value="tasks" data-slot="eq-tab">
            逐任务能耗明细 <span class="rs-tab-count">{{ taskRows.length }}</span>
          </TabsTrigger>
          <TabsTrigger value="months" data-slot="eq-tab">
            近 12 个月月度汇总 <span class="rs-tab-count">{{ summaryRows.length }}</span>
          </TabsTrigger>
        </TabsList>

        <ToggleGroup v-if="dataTab === 'tasks'" type="single" :model-value="taskFilter" size="sm" :spacing="1" class="flex-wrap" aria-label="按匹配状态筛选">
          <ToggleGroupItem value="all" data-slot="eq-filter" @click="taskFilter = 'all'">全部<span>{{ taskRows.length }}</span></ToggleGroupItem>
          <ToggleGroupItem value="ok" data-slot="eq-filter" v-if="energyConnected" @click="taskFilter = 'ok'">齐全<span>{{ okTaskCount }}</span></ToggleGroupItem>
          <ToggleGroupItem value="issue" data-slot="eq-filter" v-if="energyConnected" @click="taskFilter = 'issue'">缺项<span>{{ issueTaskCount }}</span></ToggleGroupItem>
        </ToggleGroup>
        <span v-else class="eq-panel-sub">{{ monthRangeLabel }}</span>
      </div>

      <!-- Tab 1：逐任务明细 -->
      <TabsContent value="tasks" class="min-w-0">
        <ReportPanelState v-if="loading && !taskDay" type="loading" class="min-h-[180px]" title="正在查询…" />
        <ReportPanelState v-else-if="!pagedTasks.length" class="min-h-[180px]"
          :title="taskFilter === 'all' ? '所选区间暂无任务' : '当前状态筛选下暂无任务'" />
        <template v-else>
          <AppReportTable table-id="energy-tasks" aria-label="任务能耗明细表"
            :columns="taskColumns" :items="pagedTasks" :row-key="row => row.task_id"
            :paginate="false" :max-height="null" :page="taskPage" :page-size="taskPageSize" :total="filteredTasks.length" summary
          >

            <template #header-c6><i class="lr-th-dot teal" />电耗（{{ units.electricity }}）</template>
            <template #header-c7><i class="lr-th-dot amber" />气耗（{{ units.gas }}）</template>
            <template #c0="{ index: idx }">{{ taskPageStart + idx + 1 }}</template>
            <template #c1="{ row }"><span :title="row.project_code || undefined">{{ row.project_code?.trim() || '--' }}</span></template>
            <template #c2="{ row }"><span :title="row.ship_no || undefined">{{ row.ship_no?.trim() || '--' }}</span></template>
            <template #c3="{ row }"><span :title="row.segment_name || undefined">{{ row.segment_name?.trim() || '--' }}</span></template>
            <template #c4="{ row }"><span :title="formatChineseDateTime(row.production_time)">{{ compactStartTime(row.production_time) }}</span></template>
            <template #c5="{ row }">{{ duration(row.work_time) }}</template>
            <template #c6="{ row }">
              <EnergyReading :label="`电耗（${units.electricity}）`" :value="format(row.electricity_consumption)" :evidence="row.energy_note || configurationError" />
            </template>
            <template #c7="{ row }">
              <EnergyReading :label="`气耗（${units.gas}）`" :value="format(row.gas_consumption)" :evidence="row.energy_note || configurationError" />
            </template>
            <template #c8="{ row }"><StatusBadge :severity="statusOf(row).severity">{{ statusOf(row).label }}</StatusBadge></template>
            <template #summary-c0>汇总</template>
            <template #summary-c4><span class="eq-muted">—</span></template>
            <template #summary-c5>{{ duration(summary.total_work_time) }}</template>
            <template #summary-c6>{{ format(summary.total_electricity_consumption) }}</template>
            <template #summary-c7>{{ format(summary.total_gas_consumption) }}</template>
          </AppReportTable>
          <div class="lr-pager">
            <div class="lr-pg-left">
              <span>第 {{ taskPageStart + 1 }}–{{ Math.min(taskPageStart + taskPageSize, filteredTasks.length) }} 条，共 {{ filteredTasks.length }} 条</span>
              <PageSizeSelect v-model="taskPageSize" :options="[8, 10, 20]" />
            </div>
            <AppPagination :page="taskPage" :page-size="taskPageSize" :total="filteredTasks.length" @page="taskPage = $event" />
          </div>
        </template>
      </TabsContent>

      <!-- Tab 2：近 12 个月汇总 -->
      <TabsContent value="months" class="min-w-0">
        <ReportFeedback
          v-if="summaryRefreshError && monthlyReport"
          type="warning"
          title="月度能耗后台更新失败"
          :message="summaryRefreshError"
          action-label="重新查询"
          @action="refreshAnalysisReport"
        />
        <ReportDataStatus v-else-if="monthlyReport" status-only :meta="monthlyReport.meta" />

        <ReportPanelState v-if="summaryLoading && !monthlyReport" type="loading" class="min-h-[180px]" title="正在读取月度汇总…" />
        <ReportPanelState v-else-if="!summaryRows.length" class="min-h-[180px]" title="近 12 个月暂无月度汇总" />
        <template v-else>
          <div class="eq-month-chart-wrap">
            <div ref="monthlyChartEl" class="eq-month-chart" role="img" aria-label="近12个月月度能耗汇总图" />
          </div>
          <AppReportTable table-id="energy-monthly" aria-label="近12个月月度能耗汇总表"
            :columns="monthlyColumns" :items="pagedMonths" :row-key="row => row.report_date"
            :paginate="false" :max-height="null" :page="monthPage" :page-size="monthPageSize" :total="summaryRows.length" summary
          >
            <template #header-c4><i class="lr-th-dot teal" />电耗（{{ units.electricity }}）</template>
            <template #header-c5><i class="lr-th-dot amber" />气耗（{{ units.gas }}）</template>
            <template #c0="{ index: idx }">{{ monthPageStart + idx + 1 }}</template>
            <template #c1="{ row }"><span class="font-medium">{{ summaryPeriod(row.report_date) }}</span></template>
            <template #c2="{ row }">{{ row.task_count }}</template>
            <template #c3="{ row }">{{ duration(row.work_time_seconds) }}</template>
            <template #c4="{ row }">{{ valueText(row.electricity) }}</template>
            <template #c5="{ row }">{{ valueText(row.gas) }}</template>
            <template #summary-c0>汇总</template>
            <template #summary-c2>{{ month?.total_task_count || 0 }}</template>
            <template #summary-c3>{{ duration(month?.total_work_time_seconds) }}</template>
            <template #summary-c4>{{ valueText(month?.summary?.electricity) }}</template>
            <template #summary-c5>{{ valueText(month?.summary?.gas) }}</template>
          </AppReportTable>
          <div class="lr-pager">
            <div class="lr-pg-left">
              <span>第 {{ monthPageStart + 1 }}–{{ Math.min(monthPageStart + monthPageSize, summaryRows.length) }} 条，共 {{ summaryRows.length }} 条</span>
            </div>
            <AppPagination :page="Math.min(monthPage, monthTotalPages)" :page-size="monthPageSize" :total="summaryRows.length" @page="monthPage = $event" />
          </div>
        </template>
      </TabsContent>
    </Tabs>

    <!-- ④ 统一风格智能分析（直接复用 AnalysisPanel / CuttingAnalysisBrief） -->
    <AnalysisPanel
      report-type="equipment"
      :report-date="appliedPeriodStart"
      :period-start="rangeQueryApplied ? appliedPeriodStart : ''"
      :period-end="rangeQueryApplied ? appliedPeriodEnd : ''"
      :summary-period-start="summaryPeriodStart"
      :summary-period-end="summaryPeriodEnd"
      :ready="analysisReady"
      :data-version="taskDay?.analysis_source_version || ''"
      :summary-data-version="monthlyReport?.analysis_source_version || ''"
      :energy-report="taskDay"
      :version-check-enabled="!rangeQueryApplied"
      :prefetch-latest="!queryDateRange(route.query, { maxDays: 31 })"
      @refresh-report="refreshAnalysisReport"
    />
  </div>
</template>

<style scoped>
.eq-page {
  --eq-card: light-dark(#ffffff, #1c1c1f);
  --eq-tfoot: light-dark(#f9fafb, #222226);
  --eq-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --eq-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --eq-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --eq-fg: light-dark(#111827, #f3f3f5);
  --eq-fg-2: light-dark(#374151, #d4d4d8);
  --eq-fg-3: light-dark(#525866, #9ca3af);
  --eq-teal: var(--rs-teal);
  --eq-teal-text: var(--rs-teal-text);
  --eq-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --eq-amber: var(--rs-amber);
  --eq-sky: var(--rs-sky);
  --eq-slate-bar: light-dark(#d1d5db, #3f3f46);
  --eq-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  --eq-scroll-hover: light-dark(rgb(17 24 39 / .30), rgb(255 255 255 / .32));
  --eq-shadow: light-dark(0 1px 2px rgb(15 23 42 / .03), 0 1px 2px rgb(0 0 0 / .28));

  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-bottom: 32px;
  min-width: 0;
  font-variant-numeric: tabular-nums lining-nums;
}

.eq-hero { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.eq-hero-left { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; }
.eq-hero h1 { margin: 0; font-size: 22px; font-weight: 650; letter-spacing: -0.025em; color: var(--eq-fg); }
.eq-scope-chip { font-size: 12px; font-weight: 550; color: var(--eq-teal-text); background: var(--eq-teal-soft); padding: 2px 8px; border-radius: 99px; }
.eq-range-pill { font-size: 12px; color: var(--eq-fg-3); }
.eq-query-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.eq-export { --control-height: 32px; min-width: 112px; flex-shrink: 0; }

/* ① 5 列水平细线指标带 */
.eq-kpi-strip {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
  background: var(--eq-card); border: 1px solid var(--eq-border);
  border-radius: 14px; overflow: hidden; box-shadow: var(--eq-shadow);
}
.eq-strip-cell {
  position: relative; padding: clamp(16px, 1.35cqi, 24px) clamp(18px, 1.45cqi, 26px) clamp(15px, 1.25cqi, 22px);
  display: flex; flex-direction: column; justify-content: space-between; gap: clamp(10px, 1cqi, 18px);
  border-right: 1px solid var(--eq-border); min-width: 0;
}
.eq-strip-cell:last-child { border-right: 0; }
.eq-strip-cell::before { content: ''; position: absolute; top: 0; left: clamp(18px, 1.45cqi, 26px); right: clamp(18px, 1.45cqi, 26px); height: 2px; border-radius: 0 0 2px 2px; }
.eq-strip-cell.c-teal::before { background: var(--eq-teal); }
.eq-strip-cell.c-amber::before { background: var(--eq-amber); }
.eq-strip-cell.c-sky::before { background: var(--eq-sky); }
.eq-strip-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.eq-strip-lbl { font-size: clamp(12px, 0.8cqi, 13.5px); font-weight: 500; color: var(--eq-fg-3); }
.eq-strip-meta { font-size: clamp(12px, 0.78cqi, 13px); color: var(--eq-fg-3); white-space: nowrap; }
.eq-strip-val { display: flex; align-items: baseline; gap: 5px; min-width: 0; }
.eq-strip-val strong { font-size: clamp(24px, 1.95cqi, 36px); line-height: 1.08; font-weight: 650; letter-spacing: -0.025em; color: var(--eq-fg); white-space: nowrap; }
.eq-strip-val small { font-size: clamp(12px, 0.85cqi, 14px); font-weight: 500; color: var(--eq-fg-3); }
.eq-strip-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: clamp(12px, 0.78cqi, 13px); color: var(--eq-fg-3); }
.eq-mini-bars { display: flex; align-items: flex-end; gap: clamp(2px, 0.2cqi, 3.5px); height: clamp(18px, 1.75cqi, 30px); width: clamp(60px, 5.4cqi, 96px); flex-shrink: 0; }
.eq-mini-bars i { flex: 1; display: block; border-radius: 1.5px; background: var(--eq-teal); opacity: .72; min-height: 2px; }
.eq-mini-bars.amber i { background: var(--eq-amber); }
.eq-mini-bars.sky i { background: var(--eq-sky); }
.eq-mini-bars.neutral i { background: var(--eq-fg-3); opacity: .45; }

/* ② 非对称双栏工作台 */
.eq-workspace { display: grid; grid-template-columns: minmax(0, 2.05fr) minmax(296px, 1fr); gap: 16px; align-items: stretch; }
.eq-panel {
  background: var(--eq-card); border: 1px solid var(--eq-border);
  border-radius: 14px; overflow: hidden; box-shadow: var(--eq-shadow);
  display: flex; flex-direction: column; min-width: 0;
}
.eq-panel-head {
  padding: 13px 18px; border-bottom: 1px solid var(--eq-border);
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
}
.eq-panel-title { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.eq-panel-head h2 { margin: 0; font-size: 15px; font-weight: 650; letter-spacing: -0.01em; color: var(--eq-fg); }
.eq-panel-sub { font-size: 12px; color: var(--eq-fg-3); }
.eq-chart { width: 100%; height: clamp(288px, 21cqi, 390px); }
.eq-month-chart-wrap { padding: var(--trend-padding); border-bottom: 1px solid var(--eq-border); }
.eq-month-chart { width: 100%; height: var(--trend-height); }

/* 右栏覆盖环诊断 */
.eq-diag-body { padding: clamp(18px, 1.4cqi, 26px) clamp(20px, 1.6cqi, 28px); flex: 1; display: flex; flex-direction: column; justify-content: space-between; gap: clamp(16px, 1.3cqi, 24px); }
.eq-donut-wrap { display: flex; align-items: center; justify-content: center; gap: clamp(22px, 1.8cqi, 32px); padding: 8px 0; }
.eq-donut-svg { width: clamp(132px, 9.5cqi, 168px); height: clamp(132px, 9.5cqi, 168px); flex-shrink: 0; }
.eq-donut-track { stroke: var(--eq-slot); }
.eq-donut-val { fill: var(--eq-fg); font-size: 20px; font-weight: 650; }
.eq-donut-sub { fill: var(--eq-fg-3); font-size: 12px; }
.eq-donut-legend { display: flex; flex-direction: column; gap: 9px; flex: 1; min-width: 112px; }
.eq-cov-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12.5px; }
.eq-cov-name { display: inline-flex; align-items: center; gap: 7px; color: var(--eq-fg-2); }
.eq-cov-name i { width: 8px; height: 8px; border-radius: 99px; flex-shrink: 0; }
.eq-cov-val { font-weight: 600; color: var(--eq-fg); }
.eq-cov-val small { font-weight: 400; color: var(--eq-fg-3); font-size: 12px; margin-left: 2px; }

.eq-stat-grid {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  border: 1px solid var(--eq-border); border-radius: 12px;
  overflow: hidden; background: var(--eq-tfoot);
}
.eq-stat-cell {
  padding: clamp(11px, 0.95cqi, 16px) clamp(14px, 1.15cqi, 20px); border-right: 1px solid var(--eq-border); border-bottom: 1px solid var(--eq-border);
  display: flex; flex-direction: column; gap: 3px;
}
.eq-stat-cell:nth-child(2n) { border-right: 0; }
.eq-stat-cell:nth-child(n+3) { border-bottom: 0; }
.eq-stat-cell span { font-size: clamp(12px, 0.8cqi, 13px); color: var(--eq-fg-3); }
.eq-stat-cell strong { font-size: clamp(15px, 1.1cqi, 18px); font-weight: 650; color: var(--eq-fg); white-space: nowrap; }
.eq-stat-cell small { font-size: 12px; font-weight: 400; color: var(--eq-fg-3); margin-left: 2px; }

.eq-muted { color: var(--eq-fg-3); }

@container admin-main (min-width: 1520px) {
  .eq-page { gap: 18px; }
  .eq-workspace { grid-template-columns: minmax(0, 2.05fr) minmax(360px, 1fr); gap: 18px; }
  .eq-panel-head { padding: 14px 22px; }
}

@media (max-width: 1120px) {
  .eq-kpi-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .eq-workspace { grid-template-columns: 1fr; }
}
</style>
