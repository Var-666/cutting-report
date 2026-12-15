<script setup lang="ts">
import { NModal, NTag } from 'naive-ui'
import AppReportTable from '../components/AppReportTable.vue'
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

import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AnalysisPanel from '../components/AnalysisPanel.vue'
import AppIcon from '../components/AppIcon.vue'
import WorkshopMetrics from '../components/workshop/WorkshopMetrics.vue'
import ReportDataStatus from '../components/ReportDataStatus.vue'
import ReportFeedback from '../components/ReportFeedback.vue'
import ReportTrendPanel from '../components/ReportTrendPanel.vue'
import StandardReportQuery from '../components/StandardReportQuery.vue'
import WorkshopStructureCharts from '../components/WorkshopStructureCharts.vue'
import { taskProductionDate } from '../api/reportDates.ts'
import { formatChineseDate, formatChineseDateTime as time } from '../utils/dateDisplay.ts'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { registerDeviceSwitchGuard } from '../api/deviceContext.ts'
import { useWorkshopReportData } from '../composables/useWorkshopReportData'
import { queryDateRange } from '../utils/reportRouteState'

const props = defineProps({
  exporting: Boolean,
  user: { type: Object as PropType<User>, required: true },
  mode: { type: String, default: 'manager', validator: (value: unknown) => ['manager', 'worker'].includes(String(value)) },
})
const emit = defineEmits<{ export: [payload: ReportCreateRequest, format: ExportFormat]; refreshed: [] }>()
const route = useRoute()
const exportOpen = ref(false)
const {
  isWorker, filters, appliedRouteState, result, loading, error, pageActive, chartType, dateQueryDirty,
  restoringRouteState, load, refreshAnalysisReport, applyTaskFilters, clearTaskLocation, retryReport,
  changePage, changeChartType, resetWorkerReport, mountReport, resumeReport, pauseReport,
} = useWorkshopReportData({
  mode: () => props.mode,
  beforeApply: () => clearSelectedTasks(),
  onRows: rows => reconcileVisibleTaskSelection(rows),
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
let refreshTimer: number | null = null
function stopRefreshTimer() {
  if (!refreshTimer) return
  window.clearTimeout(refreshTimer)
  refreshTimer = null
}

function startRefreshTimer() {
  if (!pageActive.value || !isWorker.value || refreshTimer) return
  refreshTimer = window.setTimeout(async () => {
    refreshTimer = null
    if (
      pageActive.value
      && document.visibilityState === 'visible'
      && result.value.report
      && !loading.value
      && !batchConfirmation.visible
      && !batchConfirmation.saving
      && !correction.visible
    ) {
      await load(result.value.page, { silent: true, ensureReport: false, force: true })
    }
    startRefreshTimer()
  }, 5000)
}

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
  if (value == null) return '--'
  const seconds = Math.max(0, Math.round(Number(value)))
  return [Math.floor(seconds / 3600), Math.floor(seconds % 3600 / 60), seconds % 60].map((item) => String(item).padStart(2, '0')).join(':')
}
function rowDate(row: WorkshopTask) { return taskProductionDate(row, filters.reportDate) }

function exportReport(format: ExportFormat) {
  if (isWorker.value || loading.value || !result.value.report || props.exporting) return
  exportOpen.value = false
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
  if (!pauseReport()) return
  exportOpen.value = false
  stopRefreshTimer()
  closeCorrection()
  closeBatchConfirmation()
  pauseFeedback()
}

onMounted(async () => {
  await mountReport()
  startRefreshTimer()
})
onActivated(() => {
  pageActive.value = true
  startRefreshTimer()
  return resumeReport(!batchConfirmation.visible && !batchConfirmation.saving)
})
onDeactivated(pausePage)
onUnmounted(pausePage)

const taskTableColumns = computed(() => [
  ...(isWorker.value ? [{ key: 'c0', title: '', width: 48, align: 'center' as const, fixed: 'left' as const, ellipsis: false }] : []),
  { key: 'c1', title: "序号", width: 56, align: 'center' },
  { key: 'c2', title: "工程号", width: 76, align: 'left' },
  { key: 'c3', title: "船名", width: 160, align: 'left' },
  { key: 'c4', title: "分段名", width: 76, align: 'left' },
  { key: 'c5', title: "程序号", width: 160, align: 'left' },
  { key: 'c6', title: "切割长度", width: 104, align: 'right' },
  { key: 'c7', title: "坡口长度", width: 104, align: 'right' },
  { key: 'c8', title: "切割时长", width: 104, align: 'center' },
  { key: 'c9', title: "时间", width: 184, align: 'left' },
  { key: 'c10', title: "确认状态", width: result.value.items.some(row => row.confirmed_by) ? 400 : 116, align: 'center', fixed: 'right', ellipsis: false },
] as const)

const workerTableColumns = [
  { key: 'c0', title: "序号", width: 56, align: 'center', fixed: 'left' },
  { key: 'c1', title: "工号", width: 90, align: 'left' },
  { key: 'c2', title: "姓名", width: 96, align: 'left' },
  { key: 'c3', title: "已确认任务", width: 104, align: 'right' },
  { key: 'c4', title: "切割长度", width: 112, align: 'right' },
  { key: 'c5', title: "切割时长", width: 104, align: 'center' },
  { key: 'c6', title: "工时占比", width: 96, align: 'right' },
  { key: 'c7', title: "最后确认时间", width: 184, align: 'left' }
] as const
</script>

<template>
  <Transition name="action-toast">
    <aside v-if="confirmationFeedback.visible" class="confirmation-feedback" :class="confirmationFeedback.type" role="status" aria-live="polite">
      <span v-if="confirmationFeedback.type === 'pending'" class="spinner dark" aria-hidden="true"></span>
      <span v-else class="confirmation-feedback-icon" aria-hidden="true">{{ confirmationFeedback.type === 'success' ? '✓' : '!' }}</span>
      <div><strong>{{ confirmationFeedback.title }}</strong><p>{{ confirmationFeedback.message }}</p></div>
      <NButton attr-type="button" aria-label="关闭确认提示" @click="closeConfirmationFeedback">×</NButton>
    </aside>
  </Transition>

    <WorkshopBatchConfirmationDialog :batch-confirmation="batchConfirmation" :user="user" @close="closeBatchConfirmation" @submit="submitBatchConfirmation" />

    <WorkshopCorrectionDialog :correction="correction" v-model:action="correction.action" v-model:worker-id="correction.workerId" v-model:reason="correction.reason" :is-worker="isWorker" :available-workers="availableWorkers" :visible-correction-reason-presets="visibleCorrectionReasonPresets" @close="requestCorrectionClose" @submit="submitCorrection" @reason="selectCorrectionReason" />

  <div class="workshop-dashboard" :class="isWorker ? 'workshop-dashboard--worker' : 'production-report'">
    <section :class="{ 'report-hero report-hero--query report-hero--illustrated': !isWorker }">
      <header class="workshop-heading" :class="{ 'report-hero-copy': !isWorker }">
        <h1>{{ isWorker ? '我的任务确认' : '车间报表' }}</h1>
        <span v-if="isWorker">{{ user.display_name }}</span>
      </header>
      <StandardReportQuery
        v-if="!isWorker"
        v-model:start-date="filters.startDate"
        v-model:end-date="filters.endDate"
        period-only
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
    <template #actions>
      <NButton v-if="!isWorker" size="small" attr-type="button" aria-haspopup="dialog"
        :loading="exporting" :disabled="loading || !result.report || exporting" @click="exportOpen = true">导出报表</NButton>
    </template>
    <template #summary>
      <form class="workshop-filters" :class="{ manager: !isWorker }" @submit.prevent="applyTaskFilters">
        <label v-if="isWorker"><span>生产日期</span><AppDatePicker v-model="filters.reportDate" required /></label>
        <label><span>工程号</span><AppSelect v-model="filters.projectName" :consistent-menu-width="isWorker" :disabled="!result.report || (!isWorker && loading)"><option value="">全部</option><option v-for="name in result.project_names" :key="name" :value="name">{{ name }}</option></AppSelect></label>
        <label><span>确认状态</span><AppSelect v-model="filters.confirmationStatus" :disabled="!result.report || (!isWorker && loading)"><option value="all">全部</option><option value="unconfirmed">未确认</option><option value="confirmed">已确认</option></AppSelect></label>
        <NButton attr-type="submit" :disabled="loading || (isWorker ? !filters.reportDate : !result.report)"><AppIcon name="sparkles" size="14" tone="current" />{{ loading ? '筛选中' : '筛选明细' }}</NButton>
      </form>
      <div v-if="result.report" class="workshop-report-state"><strong>{{ reportPeriod }} 车间报表</strong><span>{{ isWorker ? `生成人：${result.report.generated_by_name || '--'} · 生成时间：${time(result.report.generated_at)} · ` : '' }}总任务 {{ result.report.item_count }} 项 · 已确认 {{ result.report.confirmed_count }} 项</span></div>
      <div v-if="!isWorker && appliedRouteState.taskId" class="workshop-summary" role="status">正在定位任务 {{ appliedRouteState.taskId }}；范围内没有该任务时显示空结果。<NButton text :disabled="loading" @click="clearTaskLocation">清除任务定位</NButton></div>
      <div v-if="showDetailSummary" class="workshop-summary">{{ !isWorker ? `${detailScopeLabel} · ` : '' }}当前结果 {{ result.total }} 项任务 · 已确认 {{ result.confirmed_count }} 项</div>
      <div v-if="isWorker && result.report" class="workshop-batch-actions"><span>已选择 <strong>{{ selectedTaskCount }}</strong> 项待确认任务</span><div><NButton attr-type="button" :disabled="!selectedTaskCount || batchConfirmation.saving" @click="clearSelectedTasks">清空选择</NButton><NButton class="primary" attr-type="button" :disabled="!selectedTaskCount || loading || batchConfirmation.saving" @click="openBatchConfirmation()" type="primary">确认选中任务</NButton></div></div>
    </template>
    <template #table>
      <AppReportTable :columns="taskTableColumns" :items="result.items" :total="result.total" :page="result.page" :page-size="result.page_size" @page="changePage" :row-key="row => row.task_id" :row-class-name="row => (isWorker && selectedTasks.has(row.task_id)) ? 'selected' : ''" :loading="loading && (isWorker || !result.report)">
        <template #header-c0><NCheckbox :checked="allVisibleTasksSelected" :indeterminate="someVisibleTasksSelected" :disabled="!selectableTasks.length || loading || batchConfirmation.saving" aria-label="全选当前页待确认任务" @update:checked="toggleVisibleTasks($event)" /></template>
        <template #c0="{ row }"><div class="workshop-select-cell"><NCheckbox :checked="selectedTasks.has(row.task_id)" :disabled="Boolean(row.confirmed_by) || loading || batchConfirmation.saving" :aria-label="`选择任务 ${display(row.program_no)}`" @update:checked="setTaskSelected(row, $event)" /></div></template>
        <template #c1="{ row, index: rowIndex }">{{ (result.page - 1) * result.page_size + rowIndex + 1 }}</template>
        <template #c2="{ row }">{{ row.project_code?.trim() || '--' }}</template>
        <template #c3="{ row }">{{ row.ship_no?.trim() || '--' }}</template>
        <template #c4="{ row }">{{ row.segment_name?.trim() || '--' }}</template>
        <template #c5="{ row }"><div class="program-cell" :title="display(row.program_no)">{{ display(row.program_no) }}</div></template>
        <template #c6="{ row }">{{ number(row.cut_length) }}</template>
        <template #c7="{ row }">{{ number(row.groove_length) }}</template>
        <template #c8="{ row }"><div class="duration-cell">{{ duration(row.work_time) }}</div></template>
        <template #c9="{ row }"><div class="time-cell">{{ time(row.production_time) }}</div></template>
        <template #c10="{ row }"><div class="confirm-cell"><div v-if="row.confirmed_by" class="confirmation-person"><NTag :bordered="false" size="small" class="confirmed-mark">✓ {{ row.confirmed_by }}<small>{{ time(row.confirmed_at) }}</small></NTag><NButton v-if="isOwnConfirmation(row)" attr-type="button" class="correction-button" :disabled="loading || correction.saving" @click="openCorrection(row)">撤销我的确认</NButton><NButton v-else-if="!isWorker" attr-type="button" class="correction-button" :disabled="loading || correction.saving" @click="openCorrection(row)">更正确认</NButton></div><NButton v-else-if="isWorker" attr-type="button" :disabled="loading || batchConfirmation.saving" @click="openSingleConfirmation(row)">确认是我完成</NButton><NTag v-else type="warning" size="small" class="pending-confirmation">待确认</NTag></div></template>
        <template #empty>当前条件下暂无任务</template>
      </AppReportTable>
    </template>
  </ReportTrendPanel>

    <NModal v-model:show="exportOpen" preset="card" title="导出车间报表" aria-label="导出车间报表"
      style="width:min(400px, var(--overlay-width-limit))">
      <label class="workshop-export-field">
        <span>导出图表类型</span>
        <AppSelect :model-value="chartType" aria-label="导出图表类型" @update:model-value="changeChartType">
          <option value="bar_line">柱线组合</option>
          <option value="bar">柱状图</option>
          <option value="line">折线图</option>
          <option value="area">面积图</option>
        </AppSelect>
      </label>
      <template #footer>
        <div class="workshop-export-actions">
          <NButton attr-type="button" :disabled="loading || !result.report || exporting" @click="exportReport('html')">导出 HTML</NButton>
          <NButton attr-type="button" type="primary" :disabled="loading || !result.report || exporting" @click="exportReport('pdf')">下载 PDF</NButton>
        </div>
      </template>
    </NModal>

    <WorkshopStructureCharts
      v-if="!isWorker && result.report"
      :duration-distribution="result.duration_distribution || []"
      :status-distribution="result.status_distribution || []"
      :top-cut-length-tasks="result.top_cut_length_tasks || []"
    />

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
        <template #c4="{ row: worker }">{{ number(worker.total_cut_length) }} 米</template>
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
.workshop-export-field { display:grid; gap:var(--space-2); }
.workshop-export-actions { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:var(--space-2); }
.workshop-heading { display:flex; align-items:center; justify-content:space-between; gap:var(--space-4); min-height:var(--control-height); }
.workshop-dashboard--worker .workshop-heading h1 { margin:0; font-size:var(--font-title); font-weight:600; }
.workshop-heading span { color:var(--text-color-3); font-size:var(--font-auxiliary); }
:deep(.workshop-panel),:deep(.worker-time-summary){margin-bottom:var(--space-6);border:var(--panel-border);border-radius:var(--report-panel-radius)}.workshop-filters{grid-template-columns:1.2fr 1fr auto;gap:var(--space-4);padding:var(--space-4);border-bottom:var(--border-width) solid var(--theme-border-color)}.workshop-dashboard--worker .workshop-filters{grid-template-columns:1fr 1fr 1fr auto}.workshop-filters.manager{display:flex;flex-wrap:wrap}.workshop-filters.manager>label{flex:0 1 12rem;min-width:0}.workshop-filters.manager>label:nth-child(2){flex-basis:9rem}.workshop-filters label span{margin-bottom:5px;font-size:var(--font-auxiliary)}.workshop-filters>button{min-height:var(--control-height-action);display:flex;align-items:center;justify-content:center;gap:var(--gap-compact);padding:0 15px}.workshop-report-state,.workshop-empty-report{margin:0 var(--space-4) var(--space-2);padding:var(--space-2) 0;border:0;font-size:var(--font-auxiliary)}.workshop-report-state strong,.workshop-empty-report strong{font-size:var(--font-auxiliary)}.workshop-summary{padding:0 var(--space-4) var(--space-4);font-size:var(--font-auxiliary)}:deep(.workshop-panel .report-trend-panel__table),:deep(.worker-time-summary .report-trend-panel__table){overflow-x:auto;border-color:var(--theme-border-color);border-radius:var(--radius-compact)}.pending-confirmation{display:inline-flex;align-items:center;justify-content:center;min-height:22px;padding:0 9px;border-radius:var(--radius-pill);background:rgb(var(--warning-color) / .1);color:rgb(var(--warning-color));font-weight:700}.confirm-cell{white-space:nowrap}.confirmation-person{display:inline-flex;align-items:center;gap:var(--space-2);width:auto}.confirmed-mark{display:inline-flex;flex-direction:row;white-space:nowrap;color:rgb(var(--success-color))}.confirmed-mark small{margin:0 0 0 var(--space-2)}.workshop-batch-actions{margin:0 var(--inset-compact) 9px;border:var(--border-width) solid var(--theme-border-color);border-radius:var(--radius-compact)}
@media(max-width:900px){.workshop-filters,.workshop-dashboard--worker .workshop-filters{grid-template-columns:1fr 1fr}}
@media(max-width:560px){.workshop-filters,.workshop-dashboard--worker .workshop-filters{grid-template-columns:1fr}.workshop-report-state,.workshop-empty-report{align-items:flex-start;flex-direction:column;margin:0 var(--space-4) var(--space-2);padding:var(--space-2) var(--space-3)}}
/* Match the table and panel density used by the other management reports. */
</style>
