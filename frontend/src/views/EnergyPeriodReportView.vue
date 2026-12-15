<script setup lang="ts">
import { useEnergyReportQuery } from '../composables/useEnergyReportQuery'
import { useEnergyReportData } from '../composables/useEnergyReportData'
import { useEnergyReportCharts } from '../composables/useEnergyReportCharts'
import AppReportTable from '../components/AppReportTable.vue'
import EnergyReading from '../components/EnergyReading.vue'
import type { ReportCreateRequest } from '../types/reports'

import type { ExportFormat } from '../types/api'


import { nextTick, onActivated, onBeforeUnmount, onDeactivated, watch } from 'vue'
import AnalysisPanel from '../components/AnalysisPanel.vue'
import AppIcon from '../components/AppIcon.vue'
import MetricSparkline from '../components/MetricSparkline.vue'
import ReportDataStatus from '../components/ReportDataStatus.vue'
import ReportFeedback from '../components/ReportFeedback.vue'
import ReportTrendPanel from '../components/ReportTrendPanel.vue'
import StandardReportQuery from '../components/StandardReportQuery.vue'
import { formatChineseDate, formatChineseDateTime } from '../utils/dateDisplay.ts'
import { useRoute } from 'vue-router'
import { queryDateRange } from '../utils/reportRouteState.ts'
defineProps({ exporting: Boolean })
const emit = defineEmits<{ export: [payload: ReportCreateRequest, format: ExportFormat] }>()
const route = useRoute()
const {
  anchorDate, periodStart, periodEnd, appliedPeriodStart, appliedPeriodEnd,
  summaryPeriodStart, summaryPeriodEnd, taskDay, monthlyReport, chartType, loading, summaryLoading, summaryRefreshError,
  error, pageActive, rangeQueryApplied, dateQueryDirty, analysisReady,
  loadRange, loadDefaultRanges, changeChartType, initializeReport, retryReport, refreshAnalysisReport,
} = useEnergyReportQuery()

const {
  taskRows, taskChartRows, summaryRows, summaryChartRows, month,
  units, summary, equipmentScopeLabel, energyConnected, configurationError,
  energyCoverage, deviceMetricSeries, summaryCountLabel, summarySubtitle, format,
  duration, valueText, summaryPeriod,
} = useEnergyReportData({ taskDay, monthlyReport, summaryPeriodStart, summaryPeriodEnd })
const { taskPanel, periodPanel, renderCharts, resizeCharts, disposeCharts, startResizeListening, stopResizeListening, chartsMissing } = useEnergyReportCharts({ taskDay, monthlyReport, taskChartRows, summaryChartRows, units, format, chartType, pageActive })

const energyChartOptions = [
  { value: 'bar_line', label: '柱线组合' },
  { value: 'bar', label: '双柱状图' },
  { value: 'line', label: '双折线图' },
]
const summaryTitle = '近12个月月度能耗汇总'
const summaryDateHeading = '月份'
const summaryChartLabel = '月度能耗图'
const summaryTableLabel = '近12个月月度能耗汇总表'
const summaryEmptyText = '近12个月暂无月度汇总'
function exportReport(format: ExportFormat = 'html') {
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
  }, format)
}

watch(taskDay, async () => {
  await nextTick()
  renderCharts({ summary: false })
})
watch([monthlyReport, chartType], async () => {
  await nextTick()
  renderCharts()
})
onActivated(async () => {
  await nextTick()
  if (!pageActive.value) return
  startResizeListening()
  if (chartsMissing()) renderCharts()
  resizeCharts()
})
onDeactivated(stopResizeListening)
onBeforeUnmount(() => { stopResizeListening(); disposeCharts() })

const taskTableColumns = [
  { key: 'c0', title: "序号", width: 56, align: 'center', fixed: 'left' },
  { key: 'c1', title: "工程号", width: 76, align: 'left' },
  { key: 'c2', title: "船名", width: 160, align: 'left' },
  { key: 'c3', title: "分段名", width: 76, align: 'left' },
  { key: 'c4', title: "任务开始", width: 184, align: 'left' },
  { key: 'c5', title: "切割时长", width: 96, align: 'center' },
  { key: 'c6', title: "电耗", width: 80, align: 'right' },
  { key: 'c7', title: "气耗", width: 80, align: 'right' }
] as const

const summaryTableColumns = [
  { key: 'c0', title: "序号", width: 56, align: 'center', fixed: 'left' },
  { key: 'c1', title: '', width: 112, align: 'left' },
  { key: 'c2', title: "任务数", width: 84, align: 'right' },
  { key: 'c3', title: "切割时长", width: 112, align: 'center' },
  { key: 'c4', title: "电耗", width: 104, align: 'right' },
  { key: 'c5', title: "气耗", width: 104, align: 'right' }
] as const
</script>

<template>
  <div class="production-report">
    <section class="report-hero report-hero--query report-hero--illustrated">
      <div class="report-hero-copy">
        <h1>设备报表</h1>
      </div>
      <StandardReportQuery
        v-model:start-date="periodStart"
        v-model:end-date="periodEnd"
        :chart-type="chartType"
        @update:chart-type="changeChartType"
        class="report-hero-query"
        aria-label="设备报表查询条件"
        :anchor-date="anchorDate"
        :max-days="31"
        :chart-options="energyChartOptions"
        :loading="loading"
        :show-loading="!taskDay"
        :has-data="Boolean(taskDay)"
        :date-dirty="dateQueryDirty"
        :applied-range="taskDay ? `${formatChineseDate(appliedPeriodStart)} 至 ${formatChineseDate(appliedPeriodEnd)}` : ''"
        :export-disabled="loading || !taskDay"
        :exporting="exporting"
        @submit="taskDay && !dateQueryDirty ? refreshAnalysisReport() : loadRange()"
        @export="exportReport"
        @validation-error="error = $event"
      />
    </section>

    <ReportFeedback v-if="error && (taskDay || monthlyReport)" type="error" title="设备报表更新失败" :message="error" action-label="重新查询" dismissible @action="retryReport" @dismiss="error = ''" />
    <ReportDataStatus v-else status-only :meta="taskDay?.meta" />
    <ReportFeedback v-if="!energyConnected" type="info" title="能耗暂未接入" message="当前设备暂未接入电表和气表，生产任务与工时正常统计。" />
    <ReportFeedback v-else-if="configurationError" type="warning" title="能管数据提示" :message="`${configurationError}。缺失值显示 --，不按零计算。`" />

    <section class="report-kpi-grid report-kpi-grid--five" aria-label="设备区间汇总" :aria-busy="loading">
      <article class="device-kpi report-kpi-card kpi-red">
        <span class="report-kpi-card__icon"><AppIcon name="zap" size="22" tone="current" /></span>
        <div><span class="report-kpi-card__label">电耗</span><p><strong>{{ format(summary.total_electricity_consumption) }}</strong> <small>{{ units.electricity }}</small></p></div>
        <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="deviceMetricSeries.electricity" label="任务电耗趋势" />
      </article>
      <article class="device-kpi report-kpi-card kpi-blue">
        <span class="report-kpi-card__icon"><AppIcon name="wind" size="22" tone="current" /></span>
        <div><span class="report-kpi-card__label">气耗</span><p><strong>{{ format(summary.total_gas_consumption) }}</strong> <small>{{ units.gas }}</small></p></div>
        <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="deviceMetricSeries.gas" label="任务气耗趋势" />
      </article>
      <article class="device-kpi report-kpi-card kpi-teal">
        <span class="report-kpi-card__icon"><AppIcon name="activity" size="22" tone="current" /></span>
        <div><span class="report-kpi-card__label">能耗覆盖率</span><p><strong>{{ taskDay ? energyCoverage : '--' }}</strong> <small>%</small></p><em>电 / 气数据匹配</em></div>
        <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="deviceMetricSeries.coverage" label="单项任务能耗覆盖率趋势" />
      </article>
      <article class="device-kpi report-kpi-card kpi-violet">
        <span class="report-kpi-card__icon"><AppIcon name="tasks" size="22" tone="current" /></span>
        <div><span class="report-kpi-card__label">任务数量</span><p><strong>{{ taskDay ? (summary.task_count ?? '--') : '--' }}</strong> <small>项</small></p><em>{{ equipmentScopeLabel }}</em></div>
        <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="deviceMetricSeries.tasks" label="每日任务数量趋势" />
      </article>
      <article class="device-kpi report-kpi-card kpi-cyan">
        <span class="report-kpi-card__icon"><AppIcon name="clock" size="22" tone="current" /></span>
        <div><span class="report-kpi-card__label">累计切割时长</span><p class="report-kpi-card__duration"><strong>{{ duration(summary.total_work_time) }}</strong></p></div>
        <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="deviceMetricSeries.workTime" label="单项任务切割时长趋势" />
      </article>
    </section>

    <ReportTrendPanel
      :height="245"
      ref="taskPanel"
      title="区间任务能耗明细"
      :subtitle="`${formatChineseDate(appliedPeriodStart)} 至 ${formatChineseDate(appliedPeriodEnd)}`"
      chart-label="任务能耗图"
      :loading="loading && !taskDay"
      :has-data="taskRows.length > 0"
      :empty="Boolean(taskDay) && !taskRows.length"
      :error="!taskDay ? error : ''"
      empty-title="所选区间暂无任务"
      empty-message="当前统计区间没有可展示的设备任务，可调整日期后重新查询。"
      @retry="retryReport"
    >
    <template #table>
        <AppReportTable flex-height :columns="taskTableColumns" :items="taskRows" :row-key="row => row.task_id" :paginate="false" aria-label="任务能耗明细表" summary>
        <template #c0="{ row, index: rowIndex }">{{ rowIndex + 1 }}</template>
        <template #c1="{ row }">{{ row.project_code?.trim() || '--' }}</template>
        <template #c2="{ row }">{{ row.ship_no?.trim() || '--' }}</template>
        <template #c3="{ row }">{{ row.segment_name?.trim() || '--' }}</template>
        <template #c4="{ row }">{{ formatChineseDateTime(row.production_time) }}</template>
        <template #c5="{ row }">{{ duration(row.work_time) }}</template>
        <template #c6="{ row }"><EnergyReading :label="`电耗（${units.electricity}）`" :value="format(row.electricity_consumption)" :evidence="row.energy_note" /></template>
        <template #c7="{ row }"><EnergyReading :label="`气耗（${units.gas}）`" :value="format(row.gas_consumption)" :evidence="row.energy_note" /></template>
        <template #summary-c0>汇总</template>
        <template #summary-c1></template>
        <template #summary-c2></template>
        <template #summary-c3></template>
        <template #summary-c4>--</template>
        <template #summary-c5>{{ duration(summary.total_work_time) }}</template>
        <template #summary-c6>{{ format(summary.total_electricity_consumption) }}</template>
        <template #summary-c7>{{ format(summary.total_gas_consumption) }}</template>
        <template #empty>{{ loading ? '正在查询…' : '所选区间暂无任务' }}</template>
      </AppReportTable>
    </template>
    </ReportTrendPanel>

    <ReportFeedback v-if="summaryRefreshError && monthlyReport" type="warning" title="月度能耗后台更新失败" :message="summaryRefreshError" action-label="重新查询" @action="refreshAnalysisReport" />
    <ReportDataStatus v-else status-only :meta="monthlyReport?.meta" />
    <ReportTrendPanel
      :height="245"
      ref="periodPanel"
      :title="summaryTitle"
      :subtitle="summarySubtitle"
      :chart-label="summaryChartLabel"
      :loading="summaryLoading && !monthlyReport"
      :has-data="summaryRows.length > 0"
      :empty="Boolean(monthlyReport) && !summaryRows.length"
      :error="!monthlyReport ? summaryRefreshError : ''"
      :empty-title="summaryEmptyText"
      empty-message=""
      @retry="refreshAnalysisReport"
    >
    <template #table><AppReportTable flex-height :columns="summaryTableColumns" :items="summaryRows" :row-key="row => row.report_date" :paginate="false" :aria-label="summaryTableLabel" summary>
        <template #header-c1>{{ summaryDateHeading }}</template>
        <template #c0="{ row, index: rowIndex }">{{ rowIndex + 1 }}</template>
        <template #c1="{ row }">{{ summaryPeriod(row.report_date) }}</template>
        <template #c2="{ row }">{{ row.task_count }}</template>
        <template #c3="{ row }">{{ duration(row.work_time_seconds) }}</template>
        <template #c4="{ row }">{{ valueText(row.electricity) }}</template>
        <template #c5="{ row }">{{ valueText(row.gas) }}</template>
        <template #summary-c0>汇总</template>
        <template #summary-c1></template>
        <template #summary-c2>{{ month?.total_task_count || 0 }}</template>
        <template #summary-c3>{{ duration(month?.total_work_time_seconds) }}</template>
        <template #summary-c4>{{ valueText(month?.summary?.electricity) }}</template>
        <template #summary-c5>{{ valueText(month?.summary?.gas) }}</template>
      <template #empty>{{ summaryLoading ? '正在查询…' : summaryEmptyText }}</template>
      </AppReportTable></template>
    </ReportTrendPanel>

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
.device-kpi {
  --kpi-color:rgb(var(--info-color)); --kpi-soft:rgb(var(--info-color) / .1);
  transition:transform .18s ease,box-shadow .18s ease;
  animation:surface-in .42s cubic-bezier(.2,.75,.25,1) both;
}
.device-kpi:hover { transform:var(--kpi-hover-transform); box-shadow:var(--theme-shadow); }
.device-kpi:nth-child(2) { animation-delay:.04s; }
.device-kpi:nth-child(3) { animation-delay:.08s; }
.device-kpi:nth-child(4) { animation-delay:.12s; }
.device-kpi:nth-child(5) { animation-delay:.16s; }
.device-kpi.kpi-red { --kpi-color:var(--text-color-3); }
.device-kpi.kpi-violet { --kpi-color:rgb(var(--primary-color)); --kpi-soft:rgb(var(--primary-color) / .1); }
.device-kpi:hover .report-kpi-card__icon { transform:scale(1.08) rotate(-3deg); }
.device-kpi em { color:var(--muted); overflow-wrap:anywhere; }
.device-kpi .report-kpi-card__trend { opacity:.72; align-self:end; }
:deep(.report-trend-panel__chart),:deep(.report-trend-panel__table) { border-color:var(--theme-border-color); border-radius:6px; }
:deep(.report-trend-panel__chart) { height:var(--report-trend-height); overflow:hidden; }
@media (max-width:900px) {
  :deep(.report-trend-panel) { --report-trend-height:270px!important; }
}
@media (prefers-reduced-motion:reduce) {
  .device-kpi { animation:none; transition:none; }
}
:deep(.report-trend-panel__table) {
  height:var(--report-trend-height)!important;
  overflow:hidden!important;
  scrollbar-gutter:auto;
}
</style>
