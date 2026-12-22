<script setup lang="ts">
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
  summaryPeriodStart, summaryPeriodEnd, taskDay, monthlyReport, chartType, loading, summaryLoading, summaryRefreshError,
  error, pageActive, rangeQueryApplied, dateQueryDirty, analysisReady,
  loadRange, changeChartType, retryReport, refreshAnalysisReport,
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
  taskDay, monthlyReport, taskChartRows, summaryChartRows, units, format, chartType, pageActive,
})

const chartOptions = [
  { value: 'bar_line', label: '柱线' },
  { value: 'bar', label: '柱状' },
  { value: 'line', label: '折线' },
  { value: 'area', label: '面积' },
] as const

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

// Coverage breakdown derived strictly from taskDay records.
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
  const hours = totalSec != null && totalSec > 0 ? totalSec / 3600 : null

  return {
    avgElec: totalE != null && elecCount > 0 ? totalE / elecCount : null,
    avgGas: totalG != null && gasCount > 0 ? totalG / gasCount : null,
    elecPerHour: totalE != null && hours ? totalE / hours : null,
    gasPerHour: totalG != null && hours ? totalG / hours : null,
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
  if (!energyConnected.value) return { label: '未接入', cls: 'off' } as const
  const hasE = row.electricity_consumption != null
  const hasG = row.gas_consumption != null
  if (hasE && hasG) return { label: '齐全', cls: 'ok' } as const
  if (hasE) return { label: '缺气表', cls: 'warn' } as const
  if (hasG) return { label: '缺电表', cls: 'warn' } as const
  return { label: '缺失', cls: 'off' } as const
}

function compactStartTime(value: string | null | undefined) {
  if (!value) return '--'
  const match = value.match(/(\d{2}-\d{2})[T\s](\d{2}:\d{2})/)
  return match ? `${match[1]} ${match[2]}` : formatChineseDateTime(value)
}

function rowBarWidth(value: number | null | undefined, max: number) {
  if (value == null || !Number.isFinite(value) || value <= 0 || max <= 0) return '0%'
  return `${Math.min(100, Math.round((value / max) * 100))}%`
}

const maxTaskElec = computed(() => Math.max(...taskRows.value.map(r => r.electricity_consumption ?? 0), 1))
const maxTaskGas = computed(() => Math.max(...taskRows.value.map(r => r.gas_consumption ?? 0), 1))
const maxMonthElec = computed(() => Math.max(...summaryRows.value.map(r => r.electricity.value ?? 0), 1))
const maxMonthGas = computed(() => Math.max(...summaryRows.value.map(r => r.gas.value ?? 0), 1))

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

const visibleTaskPages = computed(() => {
  const total = taskTotalPages.value
  const current = Math.min(taskPage.value, total)
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  const items: (number | '...')[] = [1]
  if (current > 3) items.push('...')
  for (let p = Math.max(2, current - 1); p <= Math.min(total - 1, current + 1); p++) items.push(p)
  if (current < total - 2) items.push('...')
  items.push(total)
  return items
})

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

function sortGlyph(key: 'time' | 'dur' | 'elec' | 'gas') {
  if (sortKey.value !== key) return '↕'
  return sortDir.value === -1 ? '↓' : '↑'
}

watch([taskFilter, taskPageSize], () => { taskPage.value = 1 })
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
      chart_type: chartType.value,
      summary_period_start: summaryPeriodStart.value,
      summary_period_end: summaryPeriodEnd.value,
    },
  }, formatType)
}

function submitQuery() {
  if (taskDay.value && !dateQueryDirty.value) refreshAnalysisReport().catch(() => {})
  else loadRange().catch(() => {})
}

watch([taskDay, monthlyReport, chartType], ([day, mon, type], [oldDay, oldMon, oldType]) => {
  const unitsChanged = day?.units.electricity !== oldDay?.units.electricity || day?.units.gas !== oldDay?.units.gas
  renderCharts({
    task: day !== oldDay || type !== oldType,
    summary: unitsChanged || mon !== oldMon || type !== oldType,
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
        <div class="eq-seg" role="group" aria-label="图表类型">
          <button
            v-for="opt in chartOptions"
            :key="opt.value"
            type="button"
            data-slot="eq-chart-type"
            :class="{ active: chartType === opt.value }"
            @click="changeChartType(opt.value)"
          >
            {{ opt.label }}
          </button>
        </div>
        <button
          type="button"
          data-slot="eq-submit"
          class="eq-btn-primary"
          :disabled="loading"
          @click="submitQuery"
        >
          {{ loading ? '更新中…' : '更新报表' }}
        </button>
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
    <div v-else-if="taskDay && !energyConnected" class="eq-state-banner" role="status">
      能耗数据源暂未接入，电耗与气耗保留为空状态，任务数与切割时长仍正常统计。
    </div>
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
          <span class="eq-strip-meta">{{ !energyConnected ? '未接入' : configurationError ? '异常' : '双表' }}</span>
        </div>
        <div class="eq-strip-val">
          <strong>{{ taskDay ? (energyCoverage ?? '--') : '--' }}</strong>
          <small>%</small>
        </div>
        <div class="eq-strip-foot">
          <span>{{ energyConnected ? `${coverageStats.both} / ${coverageStats.total} 项` : '待接入能管' }}</span>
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
          <div class="eq-legend" aria-hidden="true">
            <span><i class="lg-box" />电耗 ({{ units.electricity }})</span>
            <span><i class="lg-line" />气耗 ({{ units.gas }})</span>
          </div>
        </header>
        <div v-if="loading && !taskDay" class="eq-chart-state" role="status">正在读取任务能耗…</div>
        <div v-else-if="error && !taskDay" class="eq-chart-state is-error">
          <span>{{ error }}</span>
          <button type="button" data-slot="eq-retry" class="eq-ghost-btn" @click="retryReport">重试</button>
        </div>
        <div v-else-if="!taskChartRows.length" class="eq-chart-state">所选区间暂无任务</div>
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
    <section class="eq-panel">
      <div class="eq-tab-bar">
        <div class="eq-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            data-slot="eq-tab"
            :aria-selected="dataTab === 'tasks'"
            class="eq-tab-btn"
            :class="{ active: dataTab === 'tasks' }"
            @click="dataTab = 'tasks'"
          >
            逐任务能耗明细 <span class="eq-tab-cnt">{{ taskRows.length }}</span>
          </button>
          <button
            type="button"
            role="tab"
            data-slot="eq-tab"
            :aria-selected="dataTab === 'months'"
            class="eq-tab-btn"
            :class="{ active: dataTab === 'months' }"
            @click="dataTab = 'months'"
          >
            近 12 个月月度汇总 <span class="eq-tab-cnt">{{ summaryRows.length }}</span>
          </button>
        </div>

        <div v-if="dataTab === 'tasks'" class="eq-filter-pills" role="group" aria-label="按匹配状态筛选">
          <button
            type="button"
            data-slot="eq-filter"
            class="eq-fpill"
            :class="{ active: taskFilter === 'all' }"
            @click="taskFilter = 'all'"
          >
            全部<span>{{ taskRows.length }}</span>
          </button>
          <button
            v-if="energyConnected"
            type="button"
            data-slot="eq-filter"
            class="eq-fpill"
            :class="{ active: taskFilter === 'ok' }"
            @click="taskFilter = 'ok'"
          >
            齐全<span>{{ okTaskCount }}</span>
          </button>
          <button
            v-if="energyConnected"
            type="button"
            data-slot="eq-filter"
            class="eq-fpill"
            :class="{ active: taskFilter === 'issue' }"
            @click="taskFilter = 'issue'"
          >
            缺项<span>{{ issueTaskCount }}</span>
          </button>
        </div>
        <span v-else class="eq-panel-sub">{{ monthRangeLabel }}</span>
      </div>

      <!-- Tab 1：逐任务明细 -->
      <div v-show="dataTab === 'tasks'">
        <div v-if="loading && !taskDay" class="eq-table-state" role="status">正在查询…</div>
        <div v-else-if="!pagedTasks.length" class="eq-table-state">
          {{ taskFilter === 'all' ? '所选区间暂无任务' : '当前状态筛选下暂无任务' }}
        </div>
        <template v-else>
          <div class="eq-tbl-wrap">
            <table class="lr-dt" aria-label="任务能耗明细表">
              <colgroup>
                <col style="width: 6%" />
                <col style="width: 11%" />
                <col style="width: 15%" />
                <col style="width: 8%" />
                <col style="width: 12%" />
                <col style="width: 10%" />
                <col style="width: 14%" />
                <col style="width: 14%" />
                <col style="width: 10%" />
              </colgroup>
              <thead>
                <tr>
                  <th class="idx">序号</th>
                  <th>工程号</th>
                  <th>船名</th>
                  <th>分段名</th>
                  <th class="sortable" :class="{ sorted: sortKey === 'time' }" @click="toggleSort('time')">
                    任务开始<span class="eq-sort-ico">{{ sortGlyph('time') }}</span>
                  </th>
                  <th class="num sortable" :class="{ sorted: sortKey === 'dur' }" @click="toggleSort('dur')">
                    切割时长<span class="eq-sort-ico">{{ sortGlyph('dur') }}</span>
                  </th>
                  <th class="num sortable" :class="{ sorted: sortKey === 'elec' }" @click="toggleSort('elec')">
                    <i class="lr-th-dot teal" />电耗（{{ units.electricity }}）<span class="eq-sort-ico">{{ sortGlyph('elec') }}</span>
                  </th>
                  <th class="num sortable" :class="{ sorted: sortKey === 'gas' }" @click="toggleSort('gas')">
                    <i class="lr-th-dot amber" />气耗（{{ units.gas }}）<span class="eq-sort-ico">{{ sortGlyph('gas') }}</span>
                  </th>
                  <th>匹配状态</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, idx) in pagedTasks" :key="row.task_id">
                  <td class="idx">{{ taskPageStart + idx + 1 }}</td>
                  <td class="code" :title="row.project_code || undefined">{{ row.project_code?.trim() || '--' }}</td>
                  <td :title="row.ship_no || undefined">{{ row.ship_no?.trim() || '--' }}</td>
                  <td class="code" :title="row.segment_name || undefined">{{ row.segment_name?.trim() || '--' }}</td>
                  <td :title="formatChineseDateTime(row.production_time)">{{ compactStartTime(row.production_time) }}</td>
                  <td class="num">{{ duration(row.work_time) }}</td>
                  <td class="num">
                    <span v-if="energyConnected && row.electricity_consumption != null" class="lr-bar-cell">
                      <span class="lr-mini-bar teal"><i :style="{ width: rowBarWidth(row.electricity_consumption, maxTaskElec) }" /></span>
                      <span><EnergyReading :label="`电耗（${units.electricity}）`" :value="format(row.electricity_consumption)" :evidence="row.energy_note || configurationError" /></span>
                    </span>
                    <EnergyReading v-else :label="`电耗（${units.electricity}）`" :value="format(row.electricity_consumption)" :evidence="row.energy_note || configurationError" />
                  </td>
                  <td class="num">
                    <span v-if="energyConnected && row.gas_consumption != null" class="lr-bar-cell">
                      <span class="lr-mini-bar amber"><i :style="{ width: rowBarWidth(row.gas_consumption, maxTaskGas) }" /></span>
                      <span><EnergyReading :label="`气耗（${units.gas}）`" :value="format(row.gas_consumption)" :evidence="row.energy_note || configurationError" /></span>
                    </span>
                    <EnergyReading v-else :label="`气耗（${units.gas}）`" :value="format(row.gas_consumption)" :evidence="row.energy_note || configurationError" />
                  </td>
                  <td>
                    <span class="eq-pill" :class="statusOf(row).cls"><i />{{ statusOf(row).label }}</span>
                  </td>
                </tr>
              </tbody>
              <tfoot>
                <tr>
                  <td class="idx">汇总</td>
                  <td /><td /><td />
                  <td class="eq-muted">—</td>
                  <td class="num">{{ duration(summary.total_work_time) }}</td>
                  <td class="num">{{ format(summary.total_electricity_consumption) }}</td>
                  <td class="num">{{ format(summary.total_gas_consumption) }}</td>
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
          <div class="lr-pager">
            <div class="lr-pg-left">
              <span>第 {{ taskPageStart + 1 }}–{{ Math.min(taskPageStart + taskPageSize, filteredTasks.length) }} 条，共 {{ filteredTasks.length }} 条</span>
              <select v-model.number="taskPageSize" class="lr-pg-size" aria-label="每页条数">
                <option :value="8">8 条 / 页</option>
                <option :value="10">10 条 / 页</option>
                <option :value="20">20 条 / 页</option>
              </select>
            </div>
            <div class="lr-pg-nav">
              <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="taskPage <= 1" aria-label="上一页" @click="taskPage--">‹</button>
              <template v-for="(item, i) in visibleTaskPages" :key="`${item}-${i}`">
                <span v-if="item === '...'" class="eq-pg-ellipsis">…</span>
                <button
                  v-else
                  type="button"
                  data-slot="lr-page"
                  class="lr-pg-btn"
                  :class="{ active: item === taskPage }"
                  @click="taskPage = item"
                >
                  {{ item }}
                </button>
              </template>
              <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="taskPage >= taskTotalPages" aria-label="下一页" @click="taskPage++">›</button>
            </div>
          </div>
        </template>
      </div>

      <!-- Tab 2：近 12 个月汇总 -->
      <div v-show="dataTab === 'months'">
        <ReportFeedback
          v-if="summaryRefreshError && monthlyReport"
          type="warning"
          title="月度能耗后台更新失败"
          :message="summaryRefreshError"
          action-label="重新查询"
          @action="refreshAnalysisReport"
        />
        <ReportDataStatus v-else-if="monthlyReport" status-only :meta="monthlyReport.meta" />

        <div v-if="summaryLoading && !monthlyReport" class="eq-chart-state" role="status">正在读取月度汇总…</div>
        <div v-else-if="!summaryRows.length" class="eq-table-state">近 12 个月暂无月度汇总</div>
        <template v-else>
          <div class="eq-month-chart-wrap">
            <div ref="monthlyChartEl" class="eq-month-chart" role="img" aria-label="近12个月月度能耗汇总图" />
          </div>
          <div class="eq-tbl-wrap">
            <table class="lr-dt" aria-label="近12个月月度能耗汇总表">
              <colgroup>
                <col style="width: 7%" />
                <col style="width: 17%" />
                <col style="width: 14%" />
                <col style="width: 18%" />
                <col style="width: 22%" />
                <col style="width: 22%" />
              </colgroup>
              <thead>
                <tr>
                  <th class="idx">序号</th>
                  <th>月份</th>
                  <th class="num">任务数</th>
                  <th class="num">切割时长</th>
                  <th class="num"><i class="lr-th-dot teal" />电耗（{{ units.electricity }}）</th>
                  <th class="num"><i class="lr-th-dot amber" />气耗（{{ units.gas }}）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, idx) in pagedMonths" :key="row.report_date">
                  <td class="idx">{{ monthPageStart + idx + 1 }}</td>
                  <td class="primary">{{ summaryPeriod(row.report_date) }}</td>
                  <td class="num">{{ row.task_count }}</td>
                  <td class="num">{{ duration(row.work_time_seconds) }}</td>
                  <td class="num">
                    <span v-if="energyConnected && row.electricity.value != null" class="lr-bar-cell">
                      <span class="lr-mini-bar teal"><i :style="{ width: rowBarWidth(row.electricity.value, maxMonthElec) }" /></span>
                      <span>{{ valueText(row.electricity) }}</span>
                    </span>
                    <span v-else>{{ valueText(row.electricity) }}</span>
                  </td>
                  <td class="num">
                    <span v-if="energyConnected && row.gas.value != null" class="lr-bar-cell">
                      <span class="lr-mini-bar amber"><i :style="{ width: rowBarWidth(row.gas.value, maxMonthGas) }" /></span>
                      <span>{{ valueText(row.gas) }}</span>
                    </span>
                    <span v-else>{{ valueText(row.gas) }}</span>
                  </td>
                </tr>
              </tbody>
              <tfoot>
                <tr>
                  <td class="idx">汇总</td>
                  <td />
                  <td class="num">{{ month?.total_task_count || 0 }}</td>
                  <td class="num">{{ duration(month?.total_work_time_seconds) }}</td>
                  <td class="num">{{ valueText(month?.summary?.electricity) }}</td>
                  <td class="num">{{ valueText(month?.summary?.gas) }}</td>
                </tr>
              </tfoot>
            </table>
          </div>
          <div class="lr-pager">
            <div class="lr-pg-left">
              <span>第 {{ monthPageStart + 1 }}–{{ Math.min(monthPageStart + monthPageSize, summaryRows.length) }} 条，共 {{ summaryRows.length }} 条</span>
            </div>
            <div class="lr-pg-nav">
              <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="monthPage <= 1" aria-label="上一页" @click="monthPage--">‹</button>
              <button
                v-for="p in monthTotalPages"
                :key="p"
                type="button"
                data-slot="lr-page"
                class="lr-pg-btn"
                :class="{ active: p === monthPage }"
                @click="monthPage = p"
              >
                {{ p }}
              </button>
              <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="monthPage >= monthTotalPages" aria-label="下一页" @click="monthPage++">›</button>
            </div>
          </div>
        </template>
      </div>
    </section>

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
  --eq-hover: light-dark(rgb(15 23 42 / .028), rgb(255 255 255 / .035));
  --eq-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --eq-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --eq-fg: light-dark(#111827, #f3f3f5);
  --eq-fg-2: light-dark(#374151, #d4d4d8);
  --eq-fg-3: light-dark(#525866, #9ca3af);
  --eq-teal: light-dark(#0d9488, #2dd4bf);
  --eq-teal-text: light-dark(#0f766e, #5eead4);
  --eq-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --eq-amber: light-dark(#d97706, #f59e0b);
  --eq-amber-text: light-dark(#b45309, #fbbf24);
  --eq-amber-soft: light-dark(rgb(217 119 6 / .11), rgb(245 158 11 / .15));
  --eq-sky: light-dark(#0284c7, #38bdf8);
  --eq-slate-bar: light-dark(#d1d5db, #3f3f46);
  --eq-err-text: light-dark(#b91c1c, #fca5a5);
  --eq-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  --eq-scroll-hover: light-dark(rgb(17 24 39 / .30), rgb(255 255 255 / .32));
  --eq-btn-bg: light-dark(#111827, #f3f3f5);
  --eq-btn-fg: light-dark(#ffffff, #111827);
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
.eq-scope-chip { font-size: 12px; font-weight: 550; color: var(--eq-teal-text); background: var(--eq-teal-soft); padding: 2px 8px; border-radius: 6px; }
.eq-range-pill { font-size: 12px; color: var(--eq-fg-3); }
.eq-query-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.eq-export { --control-height: 32px; min-width: 112px; flex-shrink: 0; }
.eq-seg { display: inline-flex; align-items: center; padding: 2px; border-radius: 8px; background: var(--eq-slot); border: 1px solid var(--eq-border); }
.eq-seg button {
  appearance: none; border: 0; background: transparent; color: var(--eq-fg-3);
  font: inherit; font-size: 12px; font-weight: 500; height: 26px; padding: 0 10px;
  border-radius: 6px; cursor: pointer;
}
.eq-seg button:hover { color: var(--eq-fg); }
.eq-seg button.active { background: var(--eq-card); color: var(--eq-fg); font-weight: 600; box-shadow: var(--eq-shadow); }
.eq-btn-primary {
  appearance: none; border: 0; background: var(--eq-btn-bg); color: var(--eq-btn-fg);
  font: inherit; font-size: 12.5px; font-weight: 550; height: 32px; padding: 0 13px;
  border-radius: 8px; cursor: pointer;
}
.eq-btn-primary:disabled { opacity: .55; cursor: not-allowed; }
.eq-ghost-btn {
  appearance: none; border: 1px solid var(--eq-border-strong); background: var(--eq-card);
  color: var(--eq-fg-2); font: inherit; font-size: 12px; font-weight: 500;
  height: 28px; padding: 0 10px; border-radius: 7px; cursor: pointer;
}
.eq-state-banner {
  padding: 9px 14px; border-radius: 10px; font-size: 12.5px;
  background: var(--eq-amber-soft); color: var(--eq-amber-text);
}

/* ① 5 列水平细线指标带 */
.eq-kpi-strip {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
  background: var(--eq-card); border: 1px solid var(--eq-border);
  border-radius: 14px; overflow: hidden; box-shadow: var(--eq-shadow);
}
.eq-strip-cell {
  position: relative; padding: 15px 18px 14px;
  display: flex; flex-direction: column; gap: 8px;
  border-right: 1px solid var(--eq-border); min-width: 0;
}
.eq-strip-cell:last-child { border-right: 0; }
.eq-strip-cell::before { content: ''; position: absolute; top: 0; left: 18px; right: 18px; height: 2px; border-radius: 0 0 2px 2px; }
.eq-strip-cell.c-teal::before { background: var(--eq-teal); }
.eq-strip-cell.c-amber::before { background: var(--eq-amber); }
.eq-strip-cell.c-sky::before { background: var(--eq-sky); }
.eq-strip-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.eq-strip-lbl { font-size: 12px; font-weight: 500; color: var(--eq-fg-3); }
.eq-strip-meta { font-size: 12px; color: var(--eq-fg-3); white-space: nowrap; }
.eq-strip-val { display: flex; align-items: baseline; gap: 4px; min-width: 0; }
.eq-strip-val strong { font-size: 24px; line-height: 1.1; font-weight: 650; letter-spacing: -0.025em; color: var(--eq-fg); white-space: nowrap; }
.eq-strip-val small { font-size: 12px; font-weight: 500; color: var(--eq-fg-3); }
.eq-strip-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12px; color: var(--eq-fg-3); }
.eq-mini-bars { display: flex; align-items: flex-end; gap: 2px; height: 18px; width: 60px; flex-shrink: 0; }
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
.eq-panel-head h2 { margin: 0; font-size: 14px; font-weight: 650; letter-spacing: -0.01em; color: var(--eq-fg); }
.eq-panel-sub { font-size: 12px; color: var(--eq-fg-3); }
.eq-legend { display: inline-flex; align-items: center; gap: 14px; font-size: 12px; color: var(--eq-fg-3); }
.eq-legend span { display: inline-flex; align-items: center; gap: 6px; }
.lg-box { width: 9px; height: 9px; border-radius: 2px; background: var(--eq-teal); display: inline-block; }
.lg-line { width: 14px; height: 2.5px; border-radius: 2px; background: var(--eq-amber); display: inline-block; position: relative; }
.lg-line::after { content: ''; position: absolute; left: 50%; top: 50%; width: 5px; height: 5px; transform: translate(-50%, -50%); border-radius: 99px; background: var(--eq-card); border: 1.5px solid var(--eq-amber); }

.eq-chart { width: 100%; height: 288px; }
.eq-month-chart-wrap { padding: 10px 12px 4px; border-bottom: 1px solid var(--eq-border); }
.eq-month-chart { width: 100%; height: 224px; }
.eq-chart-state, .eq-table-state {
  min-height: 180px; display: flex; align-items: center; justify-content: center; gap: 10px;
  font-size: 13px; color: var(--eq-fg-3); padding: 24px;
}
.eq-chart-state.is-error { color: var(--eq-err-text); }

/* 右栏覆盖环诊断 */
.eq-diag-body { padding: 18px 20px; flex: 1; display: flex; flex-direction: column; justify-content: space-between; gap: 16px; }
.eq-donut-wrap { display: flex; align-items: center; justify-content: center; gap: 22px; padding: 8px 0; }
.eq-donut-svg { width: 132px; height: 132px; flex-shrink: 0; }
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
  padding: 11px 14px; border-right: 1px solid var(--eq-border); border-bottom: 1px solid var(--eq-border);
  display: flex; flex-direction: column; gap: 2px;
}
.eq-stat-cell:nth-child(2n) { border-right: 0; }
.eq-stat-cell:nth-child(n+3) { border-bottom: 0; }
.eq-stat-cell span { font-size: 12px; color: var(--eq-fg-3); }
.eq-stat-cell strong { font-size: 15px; font-weight: 650; color: var(--eq-fg); white-space: nowrap; }
.eq-stat-cell small { font-size: 12px; font-weight: 400; color: var(--eq-fg-3); margin-left: 2px; }

/* ③ Tab 切换栏 */
.eq-tab-bar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  padding: 0 18px; border-bottom: 1px solid var(--eq-border);
}
.eq-tabs { display: flex; align-items: center; gap: 24px; }
.eq-tab-btn {
  appearance: none; border: 0; border-bottom: 2px solid transparent; background: transparent;
  color: var(--eq-fg-3); font: inherit; font-size: 13px; font-weight: 500;
  height: 44px; padding: 0 2px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
}
.eq-tab-btn:hover { color: var(--eq-fg); }
.eq-tab-btn.active { color: var(--eq-fg); font-weight: 650; border-bottom-color: var(--eq-fg); }
.eq-tab-cnt { font-size: 12px; color: var(--eq-fg-3); font-weight: 400; }

.eq-filter-pills { display: inline-flex; align-items: center; gap: 4px; }
.eq-fpill {
  appearance: none; height: 26px; padding: 0 9px; border-radius: 99px;
  border: 1px solid transparent; background: transparent; color: var(--eq-fg-3);
  font: inherit; font-size: 12px; cursor: pointer;
}
.eq-fpill:hover { color: var(--eq-fg); background: var(--eq-slot); }
.eq-fpill.active { color: var(--eq-fg); font-weight: 600; background: var(--eq-tfoot); border-color: var(--eq-border); }
.eq-fpill span { margin-left: 4px; opacity: .72; }

/* 与领导 / 车间报表完全一致的表格与分页样式 */
.eq-tbl-wrap { overflow-x: auto; scrollbar-width: thin; scrollbar-color: transparent transparent; }
.eq-panel:hover .eq-tbl-wrap { scrollbar-color: var(--eq-scroll) transparent; }
.eq-tbl-wrap::-webkit-scrollbar { width: 6px; height: 6px; }
.eq-tbl-wrap::-webkit-scrollbar-track, .eq-tbl-wrap::-webkit-scrollbar-corner { background: transparent; }
.eq-tbl-wrap::-webkit-scrollbar-button { display: none; width: 0; height: 0; }
.eq-tbl-wrap::-webkit-scrollbar-thumb { background: transparent; border-radius: 99px; }
.eq-panel:hover .eq-tbl-wrap::-webkit-scrollbar-thumb { background: var(--eq-scroll); }
.eq-tbl-wrap::-webkit-scrollbar-thumb:hover { background: var(--eq-scroll-hover); }

.lr-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.lr-dt thead th {
  padding: 10px 14px; border-bottom: 1px solid var(--eq-border);
  text-align: left; font-size: 12px; font-weight: 600; color: var(--eq-fg-2);
  white-space: nowrap; background: var(--eq-tfoot); user-select: none;
}
.lr-dt th.num, .lr-dt td.num { text-align: right; }
.lr-dt th.idx, .lr-dt td.idx { text-align: center; padding-left: 14px; padding-right: 8px; color: var(--eq-fg-3); }
.lr-dt td.idx { font-size: 12.5px; }
.lr-dt th.sortable { cursor: pointer; }
.lr-dt th.sortable:hover, .lr-dt th.sorted { color: var(--eq-fg); }
.eq-sort-ico { display: inline-block; margin-left: 3px; font-size: 10px; opacity: .45; vertical-align: 1px; }
.lr-dt th.sorted .eq-sort-ico { opacity: 1; color: var(--eq-teal); }
.lr-dt th:last-child, .lr-dt td:last-child { padding-right: 18px; }
.lr-dt tbody td {
  height: 43px; padding: 0 14px; border-bottom: 1px solid var(--eq-border);
  color: var(--eq-fg-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.lr-dt tbody tr:last-child td { border-bottom: 0; }
.lr-dt tbody tr:hover td { background: var(--eq-hover); }
.lr-dt td.primary { color: var(--eq-fg); font-weight: 600; }
.lr-dt td.code { font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 12.5px; color: var(--eq-fg); }
.lr-dt tfoot td {
  height: 40px; padding: 0 14px; border-top: 1px solid var(--eq-border-strong);
  background: var(--eq-tfoot); font-size: 13px; font-weight: 650; color: var(--eq-fg);
}
.eq-muted { color: var(--eq-fg-3); }
.lr-th-dot { display: inline-block; width: 6px; height: 6px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
.lr-th-dot.teal { background: var(--eq-teal); }
.lr-th-dot.amber { background: var(--eq-amber); }
.lr-bar-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.lr-bar-cell > span:last-child { min-width: 58px; text-align: right; color: var(--eq-fg); }
.lr-mini-bar { width: 42px; height: 4.5px; border-radius: 99px; background: var(--eq-slot); overflow: hidden; flex-shrink: 0; }
.lr-mini-bar i { display: block; height: 100%; border-radius: 99px; }
.lr-mini-bar.teal i { background: var(--eq-teal); }
.lr-mini-bar.amber i { background: var(--eq-amber); }

.eq-pill { display: inline-flex; align-items: center; gap: 5px; height: 22px; padding: 0 8px; border-radius: 99px; font-size: 12px; font-weight: 550; }
.eq-pill i { width: 5.5px; height: 5.5px; border-radius: 99px; background: currentColor; }
.eq-pill.ok { background: var(--eq-teal-soft); color: var(--eq-teal-text); }
.eq-pill.warn { background: var(--eq-amber-soft); color: var(--eq-amber-text); font-weight: 600; }
.eq-pill.off { background: var(--eq-slot); color: var(--eq-fg-3); }

.lr-pager {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 8px 18px; border-top: 1px solid var(--eq-border); font-size: 12px; color: var(--eq-fg-3);
}
.lr-pg-left { display: flex; align-items: center; gap: 8px; white-space: nowrap; }
.lr-pg-size {
  width: auto; flex-shrink: 0; height: 24px; padding: 0 6px; border-radius: 6px; border: 1px solid var(--eq-border);
  background: var(--eq-card); color: var(--eq-fg); font: inherit; font-size: 12px;
}
.lr-pg-nav { display: flex; align-items: center; gap: 3px; }
.lr-pg-btn {
  appearance: none; border: 1px solid transparent; background: transparent; color: var(--eq-fg-2);
  font: inherit; font-size: 12px; min-width: 26px; height: 26px; padding: 0 6px; border-radius: 6px; cursor: pointer;
}
.lr-pg-btn:hover:not(:disabled) { background: var(--eq-hover); color: var(--eq-fg); }
.lr-pg-btn.active { background: var(--eq-slot); border-color: var(--eq-border); color: var(--eq-fg); font-weight: 600; }
.lr-pg-btn:disabled { opacity: .35; cursor: not-allowed; }
.eq-pg-ellipsis { padding: 0 4px; color: var(--eq-fg-3); }

@media (max-width: 1120px) {
  .eq-kpi-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .eq-workspace { grid-template-columns: 1fr; }
}
</style>
