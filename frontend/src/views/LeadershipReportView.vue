<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'

import { useLeadershipReportQuery } from '../composables/useLeadershipReportQuery'
import { useLeadershipReportData } from '../composables/useLeadershipReportData'
import { useLeadershipReportCharts } from '../composables/useLeadershipReportCharts'
import ProductionReportLayout from '@/components/reports/ProductionReportLayout.vue'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { LeadershipPeriodRecord, ReportCreateRequest } from '../types/reports'

import type { ExportFormat } from '../types/api'


import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import MetricSparkline from '@/components/common/MetricSparkline.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import { reportToday } from '../api/reportDates.ts'
import { formatChineseDate, formatChineseMonth } from '../utils/dateDisplay.ts'
import { useDeviceSwitchQuery } from '../composables/useDeviceSwitchQuery.ts'
import { queryDateRange } from '../utils/reportRouteState.ts'

defineProps({ exporting: Boolean })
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
} = useLeadershipReportQuery({ route, router, today, routeRange, pageActive, renderCharts: options => renderCharts(options) })
const {
  dailyRecords, dailyChartRecords, metricSeries, monthlyRecords, total,
  monthlyTotal, roundNumber, formatLength, formatDuration,
  metricChanges, comparisonLabel,
} = useLeadershipReportData({ report, monthlyReport, appliedPeriodStart, appliedPeriodEnd, defaultMonthlyView })
const { dailyPanel, monthlyPanel, renderCharts, disposeCharts, startResizeListening, stopResizeListening, chartsMissing } = useLeadershipReportCharts({ report, monthlyReport, dailyChartRecords, monthlyRecords, chartType, pageActive, roundNumber, formatLength })

useDeviceSwitchQuery('leadership-report', routeStateQuery)
const metrics = computed(() => [
  { key: 'taskCount', title: '完成任务', value: total.value.task_count ?? '--', unit: '项', icon: 'completed-tasks', color: 'info' },
  { key: 'cutLength', title: '切割长度', value: formatLength(total.value.cut_length_m), unit: '米', icon: 'ruler', color: 'length' },
  { key: 'grooveLength', title: '坡口长度', value: formatLength(total.value.groove_length_m), unit: '米', icon: 'angle', color: 'warning' },
  { key: 'workTime', title: '切割时长', value: formatDuration(total.value.work_time_seconds), unit: 'HH:mm:ss', icon: 'clock', color: 'duration' },
] as const)
const analysisReady = computed(() => Boolean(
  pageActive.value
  && report.value
  && (!defaultMonthlyView.value || !queryDateRange(route.query))
  && monthlyReport.value?.analysis_summary_source_version
  && snapshot.value.data_as_of
  && !loading.value
  && !monthlyLoading.value
))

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

const productionColumns = [
  { key: 'c2', title: '任务数', width: 68, align: 'right' },
  { key: 'c3', title: '切割长度（米）', width: 116, align: 'right' },
  { key: 'c4', title: '坡口长度（米）', width: 116, align: 'right' },
  { key: 'c5', title: '切割时长', width: 104, align: 'right' },
] as const
const indexColumn = { key: 'c0', title: '序号', width: 52, align: 'right', fixed: 'left' } as const
const dailyTableColumns = [indexColumn, { key: 'c1', title: '日期', width: 128, align: 'left' }, ...productionColumns] as const
const monthlyTableColumns = [indexColumn, { key: 'c1', title: '月份', width: 104, align: 'left' }, ...productionColumns] as const

const appliedRange = computed(() => appliedPeriodStart.value === appliedPeriodEnd.value
  ? formatChineseDate(appliedPeriodStart.value)
  : `${formatChineseDate(appliedPeriodStart.value)} 至 ${formatChineseDate(appliedPeriodEnd.value)}`)

function lengthCoverage(rows: LeadershipPeriodRecord[]) {
  const cut = rows.reduce((sum, row) => sum + (row.missing_cut_length_count ?? 0), 0)
  const groove = rows.reduce((sum, row) => sum + (row.missing_groove_length_count ?? 0), 0)
  return [cut && `切割长度缺 ${cut} 项`, groove && `坡口长度缺 ${groove} 项`].filter(Boolean).join('，')
}
const dailyCoverage = computed(() => lengthCoverage(dailyRecords.value))
const monthlyCoverage = computed(() => lengthCoverage(monthlyRecords.value))
</script>

<template>
  <ProductionReportLayout title="领导报表">
    <template #header>
      <StandardReportQuery
        v-model:start-date="periodStart"
        v-model:end-date="periodEnd"
        :chart-type="chartType"
        @update:chart-type="changeChartType"
        class="report-hero-query"
        aria-label="领导报表查询条件"
        :anchor-date="today"
        :loading="loading"
        :show-loading="!report"
        :has-data="Boolean(report)"
        :date-dirty="dateQueryDirty"
        :applied-range="report && snapshot.data_as_of ? appliedRange : ''"
        :export-disabled="loading || !report || !snapshot.data_as_of || snapshot.refreshing"
        :exporting="exporting"
        @submit="report && !dateQueryDirty ? refreshAnalysisReport() : loadReport(false)"
        @export="exportReport"
        @validation-error="error = $event"
      />
    </template>
    <template #feedback>
      <slot />
      <ReportFeedback v-if="error && report" type="error" title="报表更新失败" :message="error" action-label="重新查询" dismissible @action="retryReport" @dismiss="error = ''" />
      <ReportDataStatus v-else-if="report" status-only :meta="{ report_data: report.meta?.report_data ?? snapshot }" />
      <p v-if="dailyCoverage" role="status" class="report-data-note">当前区间{{ dailyCoverage }}，长度仅汇总已记录的数据。</p>
    </template>
    <template #metrics>
      <section class="report-kpi-grid" aria-label="区间汇总" :aria-busy="loading">
        <HomeKpiCard v-for="card in metrics" :key="card.key" variant="report" :title="card.title"
          :value="card.value" :unit="card.unit" :icon="card.icon" :color="`rgb(var(--${card.color}-color))`">
          <template #value>
            <p class="metric-value">
              {{ card.value }} <small>{{ card.unit }}</small>
            </p>
          </template>
          <template #footer>
            <div class="metric-comparison">
              <span v-if="metricChanges[card.key]" :class="card.key !== 'workTime' && metricChanges[card.key]?.significant ? metricChanges[card.key]?.direction : undefined">
                <AppIcon :name="metricChanges[card.key]?.direction === 'down' ? 'arrow-down' : metricChanges[card.key]?.direction === 'flat' ? 'activity' : 'arrow-up'" size="12" />
                {{ metricChanges[card.key]?.value }}% <span class="metric-note">{{ comparisonLabel }}</span>
              </span>
              <MetricSparkline variant="bar" :values="metricSeries[card.key]" :label="`每日${card.title}趋势`" />
            </div>
          </template>
        </HomeKpiCard>
      </section>
    </template>
    <template #trends>
      <ReportTrendPanel class="leadership-trend" ref="dailyPanel" :summary-table-rows="5" title="生产趋势" chart-label="区间每日趋势图"
        :subtitle="dailyRecords.length ? `每日生产明细 · 共 ${dailyRecords.length} 天` : ''"
        :note="snapshot.data_as_of ? appliedRange : '按生产日统计'"
        :loading="loading || refreshLoading" :has-data="dailyRecords.length > 0"
        :empty="Boolean(snapshot.data_as_of) && !dailyRecords.length" :error="!snapshot.data_as_of ? error : ''"
        loading-title="正在读取区间生产数据" empty-title="所选区间暂无已完成任务" @retry="retryReport">
        <template #table>
          <AppReportTable aria-label="每日生产明细" flex-height :auto-fit="false" :columns="dailyTableColumns" :items="dailyRecords" :row-key="row => row.period_start" :paginate="false" summary>
            <template #c0="{ row, index: rowIndex }">{{ rowIndex + 1 }}</template>
            <template #c1="{ row }">{{ formatChineseDate(row.period_start) }}</template>
            <template #c2="{ row }">{{ row.task_count }}</template>
            <template #c3="{ row }"><span :title="row.missing_cut_length_count ? `另有 ${row.missing_cut_length_count} 项任务缺少切割长度` : undefined">{{ formatLength(row.cut_length_m) }}</span></template>
            <template #c4="{ row }"><span :title="row.missing_groove_length_count ? `另有 ${row.missing_groove_length_count} 项任务缺少坡口长度` : undefined">{{ formatLength(row.groove_length_m) }}</span></template>
            <template #c5="{ row }"><div class="duration-cell">{{ formatDuration(row.work_time_seconds) }}</div></template>
            <template #summary-c0>汇总</template>
            <template #summary-c1></template>
            <template #summary-c2>{{ total.task_count }}</template>
            <template #summary-c3>{{ formatLength(total.cut_length_m) }}</template>
            <template #summary-c4>{{ formatLength(total.groove_length_m) }}</template>
            <template #summary-c5>{{ formatDuration(total.work_time_seconds) }}</template>
            <template #empty>所选区间暂无已完成任务</template>
          </AppReportTable>
        </template>
      </ReportTrendPanel>
    </template>
    <template #monthly>
      <ReportTrendPanel class="leadership-trend" ref="monthlyPanel" title="近 12 个月生产统计" :note="`${formatChineseDate(monthlyPeriodStart)} 至 ${formatChineseDate(monthlyPeriodEnd)}`" chart-label="近12个月月度趋势图" :summary-table-rows="5" :loading="monthlyLoading && !monthlyReport" :has-data="monthlyRecords.length > 0" :empty="Boolean(monthlyReport) && !monthlyRecords.length" :error="!monthlyReport ? error : ''" loading-title="正在读取近12个月趋势" loading-message="月度汇总独立加载，不影响当前区间明细。" empty-title="近12个月暂无已完成任务" empty-message="" @retry="loadDefaultReport">
        <template #table>
            <AppReportTable flex-height :auto-fit="false" :columns="monthlyTableColumns" :items="monthlyRecords" :row-key="row => row.period_start" :paginate="false" summary>
            <template #c0="{ row, index: rowIndex }">{{ rowIndex + 1 }}</template>
            <template #c1="{ row }">{{ formatChineseMonth(row.period_start) }}</template>
            <template #c2="{ row }">{{ row.task_count }}</template>
            <template #c3="{ row }"><span :title="row.missing_cut_length_count ? `另有 ${row.missing_cut_length_count} 项任务缺少切割长度` : undefined">{{ formatLength(row.cut_length_m) }}</span></template>
            <template #c4="{ row }"><span :title="row.missing_groove_length_count ? `另有 ${row.missing_groove_length_count} 项任务缺少坡口长度` : undefined">{{ formatLength(row.groove_length_m) }}</span></template>
            <template #c5="{ row }"><div class="duration-cell">{{ formatDuration(row.work_time_seconds) }}</div></template>
            <template #summary-c0>汇总</template>
            <template #summary-c1></template>
            <template #summary-c2>{{ monthlyTotal.task_count }}</template>
            <template #summary-c3>{{ formatLength(monthlyTotal.cut_length_m) }}</template>
            <template #summary-c4>{{ formatLength(monthlyTotal.groove_length_m) }}</template>
            <template #summary-c5>{{ formatDuration(monthlyTotal.work_time_seconds) }}</template>
            <template #empty>近12个月暂无已完成任务</template>
          </AppReportTable>
        </template>
        <template #footer>
          <p v-if="monthlyCoverage" class="report-data-note">近 12 个月{{ monthlyCoverage }}，长度仅汇总已记录的数据。补齐源数据后可刷新核对。</p>
          <ReportDataStatus v-if="monthlyReport && monthlyReport !== report && !error" status-only
            :meta="{ report_data: monthlyReport.meta?.report_data ?? monthlyReport.snapshot }" />
        </template>
      </ReportTrendPanel>
    </template>
    <template #analysis>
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
        @refresh-report="refreshAnalysisReport"
      />
    </template>
  </ProductionReportLayout>
</template>

<style scoped>
/* Reserve space for all six columns and a desktop scrollbar. */
.leadership-trend { --table-cell-padding:var(--space-1) var(--space-2); }
.leadership-trend :deep(.report-trend-panel__table) { border:0; }
@container report-panel (min-width:980px) {
  .leadership-trend :deep(.report-trend-panel__content) { grid-template-columns:minmax(0,2fr) minmax(610px,3fr); }
}
@container report-panel (width < 980px) {
  .leadership-trend :deep(.report-trend-panel__content) { grid-template-columns:minmax(0,1fr); }
  .leadership-trend :deep(.report-trend-panel__table) { height:auto; }
  .leadership-trend :deep([data-slot="table-container"]) { max-height:var(--report-trend-height); }
}

.metric-comparison { display:flex; flex-wrap:wrap; align-items:center; gap:var(--space-1); font-size:var(--font-auxiliary); }
.metric-comparison > span { display:flex; align-items:center; gap:var(--space-1); }
.metric-comparison .up svg { color:rgb(var(--error-color)); }
.metric-comparison .down svg { color:rgb(var(--success-color)); }
.metric-comparison .flat { color:var(--muted-foreground); }
.metric-comparison .data-sparkline { width:var(--kpi-trend-width); height:var(--kpi-trend-height); margin-left:auto; }
.report-data-note { margin:0; padding:var(--space-2) var(--space-4); color:var(--muted-foreground); font-size:var(--font-auxiliary); }
</style>
