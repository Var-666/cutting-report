<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Spinner } from '@/components/ui/spinner'
import ReportHeading from '@/components/reports/ReportHeading.vue'
import { Check, CircleAlert, CircleCheck, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import StatusBadge from '@/components/common/StatusBadge.vue'
import { useReportLifecycle } from '../composables/useReportLifecycle'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import WorkshopCorrectionDialog from '../components/workshop/WorkshopCorrectionDialog.vue'
import WorkshopBatchConfirmationDialog from '../components/workshop/WorkshopBatchConfirmationDialog.vue'
import { useWorkshopConfirmation } from '../composables/useWorkshopConfirmation'
import { useWorkshopCorrection } from '../composables/useWorkshopCorrection'
import type { ReportCreateRequest } from '../types/reports'

import type { PropType } from 'vue'
import type { ExportFormat } from '../types/api'
import type { User } from '../types/auth'
import type { WorkshopTask } from '../types/reports'
import type { WorkshopAnalysisScope } from '../api/generated/types.gen'

import { computed, defineAsyncComponent, onMounted, onUnmounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import WorkshopMetrics from '../components/workshop/WorkshopMetrics.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import { taskProductionDate } from '../api/reportDates.ts'
import { formatChineseDate, formatChineseDateTime as time, formatSeconds } from '../utils/dateDisplay.ts'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { registerDeviceSwitchGuard } from '../router/deviceSwitch'
import { useWorkshopReportData } from '../composables/useWorkshopReportData'
import { queryDateRange } from '../utils/reportRouteState'

const WorkshopStructureCharts = defineAsyncComponent(() => import('@/components/workshop/WorkshopStructureCharts.vue'))

const props = defineProps({
  exporting: Boolean,
  user: { type: Object as PropType<User>, required: true },
  mode: { type: String, default: 'manager', validator: (value: unknown) => ['manager', 'worker'].includes(String(value)) },
})
const emit = defineEmits<{ export: [payload: ReportCreateRequest, format: ExportFormat]; refreshed: [] }>()
const route = useRoute()
const {
  isWorker, filters, appliedRouteState, result, latestDate, loading, error, pageActive, chartType, dateQueryDirty,
  restoringRouteState, load, refreshAnalysisReport, applyTaskFilters, clearTaskLocation, retryReport,
  changePage, changeChartType, resetWorkerReport, mountReport, resumeReport, pauseReport,
} = useWorkshopReportData({
  mode: () => props.mode,
  beforeApply: () => clearSelectedTasks(),
  onRows: rows => reconcileVisibleTaskSelection(rows),
  workerBusy: () => batchConfirmation.visible || batchConfirmation.saving || correction.visible,
  onWorkerRefreshed: () => emit('refreshed'),
})
const workshopScope = computed<WorkshopAnalysisScope>(() => ({
  project_code: appliedRouteState.projectName || undefined,
  task_id: appliedRouteState.taskId || undefined,
  confirmation_status: appliedRouteState.confirmationStatus === 'confirmed' || appliedRouteState.confirmationStatus === 'unconfirmed'
    ? appliedRouteState.confirmationStatus : undefined,
}))
const reportPeriod = computed(() => {
  const report = result.value.report
  if (!report) return ''
  if (isWorker.value) return formatChineseDate(report.report_date)
  const start = formatChineseDate(report.period_start)
  return report.period_start === report.period_end ? start : `${start} 至 ${formatChineseDate(report.period_end)}`
})
const showDetailSummary = computed(() => {
  const { project_code, task_id, confirmation_status } = workshopScope.value
  const { report, total, confirmed_count } = result.value
  return Boolean(report && (isWorker.value || project_code || task_id || confirmation_status
    || total !== report.item_count || confirmed_count !== report.confirmed_count))
})
const detailScopeLabel = computed(() => [
  appliedRouteState.projectName ? `工程 ${appliedRouteState.projectName}` : '全部工程',
  workshopScope.value.confirmation_status === 'confirmed' ? '已确认' : workshopScope.value.confirmation_status === 'unconfirmed' ? '未确认' : '全部确认状态',
].join(' · '))
const {
  selectableTasks, selectedTasks, batchConfirmation, confirmationFeedback, batchDialogOpen, selectedTaskCount,
  allVisibleTasksSelected, someVisibleTasksSelected, clearSelectedTasks, setTaskSelected, toggleVisibleTasks,
  reconcileVisibleTaskSelection, openBatchConfirmation, openSingleConfirmation, closeBatchConfirmation, showConfirmationFeedback,
  closeConfirmationFeedback, submitBatchConfirmation, pauseFeedback,
} = useWorkshopConfirmation({ isWorker, user: () => props.user, result, filters, error, load })
const {
  correction, correctionDirty, correctionDialogOpen, visibleCorrectionReasonPresets, availableWorkers, isOwnConfirmation,
  openCorrection: fillCorrection, closeCorrection, selectCorrectionReason, submitCorrection,
} = useWorkshopCorrection({
  isWorker, user: () => props.user, filters, rowDate, showConfirmationFeedback,
  refresh: () => load(result.value.page, { silent: true, ensureReport: false, useAppliedFilters: !isWorker.value }),
})

const otherPageCount = computed(() => Math.max(0, selectedTaskCount.value
  - result.value.items.filter(row => selectedTasks.value.has(row.task_id)).length))
const workshopSaving = computed(() => correction.saving || batchConfirmation.saving)
const canDiscardCorrection = useUnsavedChanges(correctionDirty, '离开将丢弃尚未提交的任务更正。', workshopSaving)
const unregisterSwitchGuard = registerDeviceSwitchGuard(route.name, async () => {
  if (!await canDiscardCorrection('切换设备将丢弃尚未提交的任务更正。')) return false
  closeCorrection()
  closeBatchConfirmation()
  return true
})
onUnmounted(unregisterSwitchGuard)

async function openCorrection(row: WorkshopTask) {
  if (correction.row?.task_id === row.task_id) return
  if (await canDiscardCorrection('切换任务将丢弃尚未提交的更正内容。')) await fillCorrection(row)
}

async function requestCorrectionClose() {
  if (correction.visible && await canDiscardCorrection('关闭将丢弃尚未提交的更正内容。')) closeCorrection()
}

const analysisReady = computed(() => Boolean(
  pageActive.value
  && !isWorker.value
  && result.value.report
  && result.value.report.period_start === appliedRouteState.startDate
  && result.value.report.period_end === appliedRouteState.endDate
  && !loading.value
))
watch(() => [filters.reportDate, filters.startDate, filters.endDate], () => {
  if (restoringRouteState.value) return
  filters.projectName = ''
  filters.confirmationStatus = 'all'
  clearSelectedTasks()
  batchConfirmation.visible = false
  if (isWorker.value) resetWorkerReport()
})
watch(() => [filters.projectName, filters.confirmationStatus], () => {
  if (restoringRouteState.value) return
  clearSelectedTasks()
  batchConfirmation.visible = false
})

function display(value: string | null | undefined) { return value || '--' }
function number(value: number | null | undefined) { return value == null ? '--' : new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value) }
function duration(value: unknown) {
  return value == null ? '--' : formatSeconds(Math.max(0, Number(value)))
}
function rowDate(row: WorkshopTask) { return taskProductionDate(row, filters.reportDate) }

function exportReport(format: ExportFormat) {
  if (isWorker.value || loading.value || !result.value.report || props.exporting) return
  emit('export', {
    report_type: 'workshop',
    report_date: appliedRouteState.startDate,
    period_start: appliedRouteState.startDate,
    period_end: appliedRouteState.endDate,
    project_code: appliedRouteState.projectName || null,
    ship_no: null,
    parameters: { chart_type: chartType.value, ...(workshopScope.value.task_id ? { task_id: workshopScope.value.task_id } : {}),
      ...(workshopScope.value.confirmation_status ? { confirmation_status: workshopScope.value.confirmation_status } : {}) },
  }, format)
}

function pausePage() {
  pauseReport()
  closeCorrection()
  closeBatchConfirmation()
  pauseFeedback()
}

onMounted(mountReport)
useReportLifecycle(pageActive, () => {
  return resumeReport(!batchConfirmation.visible && !batchConfirmation.saving)
}, pausePage)

const taskTableColumns = computed(() => [
  ...(isWorker.value ? [{ key: 'c0', title: '', width: 48, align: 'center' as const, fixed: 'left' as const }] : []),
  { key: 'c1', title: "序号", width: 56, align: 'right' },
  { key: 'c2', className: 'code-column', title: "工程号", width: 76, align: 'left' },
  { key: 'c3', title: "船名", width: 160, align: 'left' },
  { key: 'c4', className: 'code-column', title: "分段名", width: 76, align: 'left' },
  { key: 'c5', className: 'code-column', title: "程序号", width: 160, align: 'left' },
  { key: 'c6', title: "切割长度（米）", width: 104, align: 'right' },
  { key: 'c7', title: "坡口长度（米）", width: 104, align: 'right' },
  { key: 'c8', title: "切割时长", width: 104, align: 'right' },
  { key: 'c9', title: "时间", width: 184, align: 'left' },
  { key: 'c10', title: "确认状态", width: result.value.items.some(row => row.confirmed_by) ? 400 : 116, align: 'center', fixed: 'right' },
] as const)

const workerTableColumns = [
  { key: 'c0', title: "序号", width: 56, align: 'right', fixed: 'left' },
  { key: 'c1', className: 'code-column', title: "工号", width: 90, align: 'left' },
  { key: 'c2', title: "姓名", width: 96, align: 'left' },
  { key: 'c3', title: "已确认任务", width: 104, align: 'right' },
  { key: 'c4', title: "切割长度（米）", width: 112, align: 'right' },
  { key: 'c5', title: "切割时长", width: 104, align: 'right' },
  { key: 'c6', title: "工时占比", width: 96, align: 'right' },
  { key: 'c7', title: "最后确认时间", width: 184, align: 'left' }
] as const
</script>

<template>
  <Transition name="action-toast">
    <aside v-if="confirmationFeedback.visible" class="confirmation-feedback" :class="confirmationFeedback.type" role="status" aria-live="polite">
      <Spinner v-if="confirmationFeedback.type === 'pending'" aria-hidden="true" />
      <CircleCheck v-else-if="confirmationFeedback.type === 'success'" aria-hidden="true" />
      <CircleAlert v-else aria-hidden="true" />
      <div><strong>{{ confirmationFeedback.title }}</strong><p>{{ confirmationFeedback.message }}</p></div>
      <Button variant="ghost" size="icon-sm" type="button" aria-label="关闭确认提示" @click="closeConfirmationFeedback"><X /></Button>
    </aside>
  </Transition>

    <WorkshopBatchConfirmationDialog :batch-confirmation="batchConfirmation" :user="user" @close="closeBatchConfirmation" @submit="submitBatchConfirmation" />

    <WorkshopCorrectionDialog :correction="correction" v-model:action="correction.action" v-model:worker-id="correction.workerId" v-model:reason="correction.reason" :is-worker="isWorker" :available-workers="availableWorkers" :visible-correction-reason-presets="visibleCorrectionReasonPresets" @close="requestCorrectionClose" @submit="submitCorrection" @reason="selectCorrectionReason" />

  <div class="workshop-dashboard" :class="isWorker ? 'workshop-dashboard--worker' : 'production-report'">
    <section :class="{ 'report-hero report-hero--query': !isWorker }">
      <header v-if="isWorker" class="workshop-heading">
        <h1>我的任务确认</h1>
        <span v-if="result.report">{{ reportPeriod }}</span>
      </header>
      <ReportHeading v-else kind="cutting">车间报表</ReportHeading>
      <StandardReportQuery
        v-if="!isWorker"
        v-model:start-date="filters.startDate"
        v-model:end-date="filters.endDate"
        :chart-type="chartType"
        chart-label="导出图表类型"
        :export-disabled="loading || !result.report"
        :exporting="exporting"
        @update:chart-type="changeChartType"
        @export="exportReport"
        class="report-hero-query"
        aria-label="车间报表查询条件"
        :anchor-date="filters.reportDate"
        :loading="loading"
        :show-loading="!result.report"
        :has-data="Boolean(result.report)"
        :date-dirty="dateQueryDirty"
        :applied-range="result.report ? `${formatChineseDate(appliedRouteState.startDate)} 至 ${formatChineseDate(appliedRouteState.endDate)}` : ''"
        @submit="applyTaskFilters"
        @validation-error="error = $event"
      />
    </section>

    <div v-if="isWorker && latestDate?.report_date === filters.reportDate &&
      (latestDate.meta?.report_data.stale || latestDate.meta?.report_data.refresh_failed)" class="workshop-summary">
      最近生产日期
      <ReportDataStatus status-only :meta="latestDate.meta" />
    </div>
    <ReportDataStatus v-if="!isWorker && !error" status-only :meta="result.meta" />
    <ReportFeedback
      v-if="error && result.report"
      type="error"
      :title="isWorker ? '任务操作未完成' : '车间报表读取失败'"
      :message="error"
      action-label="重新查询"
      dismissible
      @action="retryReport"
      @dismiss="error = ''"
    />

    <WorkshopMetrics v-if="!isWorker" :result="result" :loading="loading" />

    <WorkshopStructureCharts
      v-if="!isWorker && result.report"
      :total="result.total"
      :duration-distribution="result.duration_distribution || []"
      :status-distribution="result.status_distribution || []"
      :top-cut-length-tasks="result.top_cut_length_tasks || []"
    />

    <ReportTrendPanel
    class="workshop-panel"
    :title="isWorker ? '待确认任务表' : '区间车间报表'"
    :note="isWorker ? '只能确认尚未被其他工人确认的任务' : '已确认任务可撤销或改派'"
    :show-chart="false"
    :loading="loading && (isWorker || !result.report)"
    :has-data="result.items.length > 0"
    :empty="Boolean(result.report) && !result.items.length"
    :error="!result.report ? error : ''"
    :loading-title="isWorker ? '正在读取待确认任务' : '正在读取车间报表'"
    :empty-title="isWorker ? '当前没有待确认任务' : '当前条件下暂无任务'"
    :empty-message="isWorker ? '所选日期或筛选条件下没有需要展示的任务。' : '可以调整统计区间或筛选条件后重新查询。'"
    fit-table-content
    @retry="retryReport"
  >
    <template #summary>
      <form class="workshop-filters" :class="{ manager: !isWorker }" @submit.prevent="applyTaskFilters">
        <Field v-if="isWorker" :orientation="isWorker ? 'vertical' : 'horizontal'" v-slot="{ controlId }">
          <FieldLabel :for="controlId">生产日期</FieldLabel>
          <AppDatePicker :id="controlId" v-model="filters.reportDate" required />
        </Field>
        <Field :orientation="isWorker ? 'vertical' : 'horizontal'" v-slot="{ controlId }">
          <FieldLabel :for="controlId">工程号</FieldLabel>
          <AppSelect :id="controlId" v-model="filters.projectName" :consistent-menu-width="isWorker" :disabled="!result.report || (!isWorker && loading)"><option value="">全部</option><option v-for="name in result.project_names" :key="name" :value="name">{{ name }}</option></AppSelect>
        </Field>
        <Field :orientation="isWorker ? 'vertical' : 'horizontal'" v-slot="{ controlId }">
          <FieldLabel :for="controlId">确认状态</FieldLabel>
          <AppSelect :id="controlId" v-model="filters.confirmationStatus" :disabled="!result.report || (!isWorker && loading)"><option value="all">全部</option><option value="unconfirmed">未确认</option><option value="confirmed">已确认</option></AppSelect>
        </Field>
        <Button variant="outline" type="submit" :disabled="loading || (isWorker ? !filters.reportDate : !result.report)"><AppIcon name="search" size="14" tone="current" />{{ loading ? '筛选中' : '筛选明细' }}</Button>
      </form>
      <div v-if="result.report" class="workshop-report-state"><strong>{{ reportPeriod }} 车间报表</strong><span>{{ isWorker ? `生成人：${result.report.generated_by_name || '--'} · 生成时间：${time(result.report.generated_at)} · ` : '' }}总任务 {{ result.report.item_count }} 项 · 已确认 {{ result.report.confirmed_count }} 项</span></div>
      <div v-if="!isWorker && appliedRouteState.taskId" class="workshop-summary" role="status">正在定位任务 <span class="system-code">{{ appliedRouteState.taskId }}</span>；范围内没有该任务时显示空结果。<Button variant="link" :disabled="loading" @click="clearTaskLocation">清除任务定位</Button></div>
      <div v-if="showDetailSummary" class="workshop-summary">{{ !isWorker ? `${detailScopeLabel} · ` : '' }}当前结果 {{ result.total }} 项任务 · 已确认 {{ result.confirmed_count }} 项</div>
      <div v-if="isWorker && result.report" class="workshop-batch-actions" :class="{ 'has-selection': selectedTaskCount }">
        <span aria-live="polite" aria-atomic="true">
          已选择 <strong>{{ selectedTaskCount }}</strong> 项待确认任务
          <template v-if="otherPageCount">（含其他页 {{ otherPageCount }} 项）</template>
        </span>
        <div>
          <Button variant="outline" size="sm" type="button" :disabled="!selectedTaskCount || batchConfirmation.saving" @click="clearSelectedTasks">清空选择</Button>
          <Button size="sm" type="button" :disabled="!selectedTaskCount || loading || batchConfirmation.saving" @click="openBatchConfirmation()">确认选中任务</Button>
        </div>
      </div>
    </template>
    <template #table>
      <AppReportTable :columns="taskTableColumns" :items="result.items" :total="result.total" :page="result.page" :page-size="result.page_size" @page="changePage" :row-key="row => row.task_id" :row-class-name="row => (isWorker && selectedTasks.has(row.task_id)) ? 'selected' : ''" :loading="loading && (isWorker || !result.report)">
        <template #header-c0><Checkbox :model-value="someVisibleTasksSelected ? 'indeterminate' : allVisibleTasksSelected" :disabled="!selectableTasks.length || loading || batchConfirmation.saving" aria-label="全选当前页待确认任务" @update:model-value="toggleVisibleTasks($event === true)" /></template>
        <template #c0="{ row }"><div class="workshop-select-cell"><Checkbox :model-value="selectedTasks.has(row.task_id)" :disabled="Boolean(row.confirmed_by) || loading || batchConfirmation.saving" :aria-label="`选择任务 ${display(row.program_no)}`" @update:model-value="setTaskSelected(row, $event === true)" /></div></template>
        <template #c1="{ row, index: rowIndex }">{{ (result.page - 1) * result.page_size + rowIndex + 1 }}</template>
        <template #c2="{ row }">{{ row.project_code?.trim() || '--' }}</template>
        <template #c3="{ row }">{{ row.ship_no?.trim() || '--' }}</template>
        <template #c4="{ row }">{{ row.segment_name?.trim() || '--' }}</template>
        <template #c5="{ row }"><div class="program-cell" :title="display(row.program_no)">{{ display(row.program_no) }}</div></template>
        <template #c6="{ row }">{{ number(row.cut_length) }}</template>
        <template #c7="{ row }">{{ number(row.groove_length) }}</template>
        <template #c8="{ row }"><div class="duration-cell">{{ duration(row.work_time) }}</div></template>
        <template #c9="{ row }"><div class="time-cell">{{ time(row.production_time) }}</div></template>
        <template #c10="{ row }"><div class="confirm-cell"><div v-if="row.confirmed_by" class="confirmation-person"><StatusBadge class="confirmed-mark"><Check />{{ row.confirmed_by }}<small>{{ time(row.confirmed_at) }}</small></StatusBadge><Button variant="outline" v-if="isOwnConfirmation(row)" type="button" class="correction-button" :disabled="loading || correction.saving" @click="openCorrection(row)">撤销我的确认</Button><Button variant="outline" v-else-if="!isWorker" type="button" class="correction-button" :disabled="loading || correction.saving" @click="openCorrection(row)">更正确认</Button></div><Button variant="outline" v-else-if="isWorker" type="button" :disabled="loading || batchConfirmation.saving" @click="openSingleConfirmation(row)">确认是我完成</Button><StatusBadge v-else severity="warning" class="pending-confirmation">待确认</StatusBadge></div></template>
        <template #empty>当前条件下暂无任务</template>
      </AppReportTable>
    </template>
  </ReportTrendPanel>

    <ReportTrendPanel
    v-if="!isWorker && result.worker_summaries?.length"
    class="worker-time-summary"
    title="工人工时汇总"
    note="按当前确认人统计，只包含已确认任务"
    :show-chart="false"
    fit-table-content
  >
    <template #table>
      <AppReportTable :columns="workerTableColumns" :items="result.worker_summaries" :row-key="worker => worker.worker_id" :paginate="false">
        <template #c0="{ row: worker, index: rowIndex }">{{ rowIndex + 1 }}</template>
        <template #c1="{ row: worker }">{{ worker.company_no || '--' }}</template>
        <template #c2="{ row: worker }">{{ worker.worker_name }}</template>
        <template #c3="{ row: worker }">{{ worker.confirmed_task_count }} 项</template>
        <template #c4="{ row: worker }">{{ number(worker.total_cut_length) }}</template>
        <template #c5="{ row: worker }"><div class="duration-cell">{{ duration(worker.total_work_time_seconds) }}</div></template>
        <template #c6="{ row: worker }">{{ number(worker.work_time_share) }}%</template>
        <template #c7="{ row: worker }"><div class="time-cell">{{ time(worker.last_confirmed_at) }}</div></template>
      </AppReportTable>
    </template>
  </ReportTrendPanel>

    <AnalysisPanel
      v-if="!isWorker"
      report-type="workshop"
      :report-date="appliedRouteState.startDate"
      :period-start="appliedRouteState.startDate"
      :period-end="appliedRouteState.endDate"
      :ready="analysisReady"
      :data-version="result.analysis_source_version || ''"
      :workshop-scope="workshopScope"
      :version-check-enabled="appliedRouteState.defaultView"
      :prefetch-latest="!queryDateRange(route.query)"
      @refresh-report="refreshAnalysisReport"
    />
  </div>

</template>

<style scoped>
.workshop-heading { display:flex; align-items:center; justify-content:space-between; gap:var(--space-4); min-height:var(--control-height); }
.workshop-dashboard--worker .workshop-heading h1 { margin:0; font-size:var(--font-title); font-weight:600; }
.workshop-heading span { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.production-report > .workshop-panel,.production-report > .worker-time-summary{margin-bottom:0;border:var(--panel-border);border-radius:var(--report-panel-radius)}.workshop-filters{grid-template-columns:1.2fr 1fr auto;gap:var(--space-4);padding:var(--space-4);border-bottom:var(--border-width) solid var(--theme-border-color)}.workshop-dashboard--worker .workshop-filters{grid-template-columns:1fr 1fr 1fr auto}.workshop-filters.manager{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-3);padding:var(--space-3) var(--space-4)}
.workshop-filters.manager>[data-slot="field"]{display:flex;align-items:center;gap:var(--space-2);flex:0 1 12rem;min-width:0}
.workshop-filters.manager [data-slot="field-label"]{flex:none;margin:0;color:var(--muted-foreground);font-weight:500}
.workshop-filters.manager :deep([data-slot="select-trigger"]),.workshop-filters.manager>button{height:var(--control-height-compact);min-height:var(--control-height-compact);font-size:13px}
.workshop-filters.manager + .workshop-report-state{margin-bottom:0;padding:var(--space-3) 0 0}
.workshop-filters.manager>[data-slot="field"]:nth-child(2){flex-basis:11rem}.workshop-filters>button{min-height:var(--control-height-action);display:flex;align-items:center;justify-content:center;gap:var(--gap-compact);padding:0 15px}.workshop-report-state,.workshop-empty-report{margin:0 var(--space-4) var(--space-2);padding:var(--space-2) 0;border:0;font-size:var(--font-auxiliary)}.workshop-report-state strong,.workshop-empty-report strong{font-size:var(--font-auxiliary)}.workshop-summary{padding:0 var(--space-4) var(--space-4);font-size:var(--font-auxiliary)}:deep(.workshop-panel .report-trend-panel__table),:deep(.worker-time-summary .report-trend-panel__table){overflow-x:hidden;overflow-y:auto;border-color:var(--theme-border-color);border-radius:var(--radius-compact)}.pending-confirmation{display:inline-flex;align-items:center;justify-content:center;min-height:22px;padding:0 9px;border-radius:var(--radius-pill);background:rgb(var(--warning-color) / .1);color:rgb(var(--warning-color));font-weight:500}.confirm-cell{white-space:nowrap}.confirmation-person{display:inline-flex;align-items:center;gap:var(--space-2);width:auto}.confirmed-mark{display:inline-flex;flex-direction:row;white-space:nowrap;color:rgb(var(--success-color))}.confirmed-mark small{margin:0 0 0 var(--space-2)}.workshop-batch-actions{margin:0 var(--inset-compact) 9px;border:var(--border-width) solid var(--theme-border-color);border-radius:var(--radius-compact)}
@media(max-width:900px){.workshop-filters,.workshop-dashboard--worker .workshop-filters{grid-template-columns:1fr 1fr}}
@media(max-width:560px){.workshop-filters,.workshop-dashboard--worker .workshop-filters{grid-template-columns:1fr}.workshop-report-state,.workshop-empty-report{align-items:flex-start;flex-direction:column;margin:0 var(--space-4) var(--space-2);padding:var(--space-2) var(--space-3)}}
/* Match the table and panel density used by the other management reports. */
</style>
