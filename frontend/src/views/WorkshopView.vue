<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Spinner } from '@/components/ui/spinner'
import { Check, CircleAlert, CircleCheck, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import StatusBadge from '@/components/common/StatusBadge.vue'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import WorkshopCorrectionDialog from '../components/workshop/WorkshopCorrectionDialog.vue'
import WorkshopBatchConfirmationDialog from '../components/workshop/WorkshopBatchConfirmationDialog.vue'
import WorkshopMetrics from '../components/workshop/WorkshopMetrics.vue'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import { useWorkshopConfirmation } from '../composables/useWorkshopConfirmation'
import { useWorkshopCorrection } from '../composables/useWorkshopCorrection'
import { useWorkshopReportData } from '../composables/useWorkshopReportData'
import { useReportLifecycle } from '../composables/useReportLifecycle'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { registerDeviceSwitchGuard } from '../router/deviceSwitch'
import { taskProductionDate } from '../api/reportDates.ts'
import { formatChineseDate, formatChineseDateTime as time, formatSeconds } from '../utils/dateDisplay.ts'
import { queryDateRange } from '../utils/reportRouteState'
import { reportAsyncError } from '../api/browserObservations.ts'
import type { PropType } from 'vue'
import type { ExportFormat } from '../types/api'
import type { User } from '../types/auth'
import type { ReportCreateRequest, WorkshopTask } from '../types/reports'
import type { WorkshopAnalysisScope } from '../api/generated/types.gen'
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { useRoute } from 'vue-router'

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

const chartOptions = [
  { value: 'bar_line', label: '柱线' },
  { value: 'bar', label: '柱状' },
  { value: 'line', label: '折线' },
  { value: 'area', label: '面积' },
] as const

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

const appliedRangePill = computed(() => {
  if (!result.value.report) return ''
  const s = appliedRouteState.startDate
  const e = appliedRouteState.endDate
  if (!s || !e) return ''
  if (s === e) return formatChineseDate(s)
  return s.slice(0, 4) === e.slice(0, 4)
    ? `${formatChineseDate(s)} – ${e.slice(5, 7)}月${e.slice(8, 10)}日`
    : `${formatChineseDate(s)} – ${formatChineseDate(e)}`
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
  selectableTasks, selectedTasks, batchConfirmation, confirmationFeedback, selectedTaskCount,
  allVisibleTasksSelected, someVisibleTasksSelected, clearSelectedTasks, setTaskSelected, toggleVisibleTasks,
  reconcileVisibleTaskSelection, openBatchConfirmation, openSingleConfirmation, closeBatchConfirmation, showConfirmationFeedback,
  closeConfirmationFeedback, submitBatchConfirmation, pauseFeedback,
} = useWorkshopConfirmation({ isWorker, user: () => props.user, result, filters, error, load })

const {
  correction, correctionDirty, visibleCorrectionReasonPresets, availableWorkers, isOwnConfirmation,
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
  && !loading.value,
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
function number(value: number | null | undefined) {
  return value == null ? '--' : new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value)
}
function duration(value: unknown) {
  return value == null ? '--' : formatSeconds(Math.max(0, Number(value)))
}
function shortDateTime(value: string | null | undefined) {
  const formatted = time(value)
  return formatted.length >= 17 && formatted.includes('年') ? formatted.slice(5, 17) : formatted
}

function compactConfirmTime(value: string | null | undefined) {
  if (!value) return '--'
  const match = value.match(/^\d{4}-(\d{2}-\d{2})[T\s](\d{2}:\d{2})/)
  return match ? `${match[1]} ${match[2]}` : shortDateTime(value)
}

function rowDate(row: WorkshopTask) { return taskProductionDate(row, filters.reportDate) }

function submitFilters() {
  if (loading.value) return
  applyTaskFilters()?.catch(reportAsyncError)
}

async function applyPeriod() {
  await nextTick()
  submitFilters()
}

function selectStatus(status: 'all' | 'unconfirmed' | 'confirmed') {
  if (loading.value || !result.value.report) return
  filters.confirmationStatus = status
  submitFilters()
}

function exportReport(format: ExportFormat) {
  if (isWorker.value || loading.value || !result.value.report || props.exporting) return
  emit('export', {
    report_type: 'workshop',
    report_date: appliedRouteState.startDate,
    period_start: appliedRouteState.startDate,
    period_end: appliedRouteState.endDate,
    project_code: appliedRouteState.projectName || null,
    ship_no: null,
    parameters: {
      chart_type: chartType.value,
      ...(workshopScope.value.task_id ? { task_id: workshopScope.value.task_id } : {}),
      ...(workshopScope.value.confirmation_status ? { confirmation_status: workshopScope.value.confirmation_status } : {}),
    },
  }, format)
}

function pausePage() {
  pauseReport()
  closeCorrection()
  closeBatchConfirmation()
  pauseFeedback()
}

onMounted(mountReport)
useReportLifecycle(pageActive, () => resumeReport(!batchConfirmation.visible && !batchConfirmation.saving), pausePage)

const totalPages = computed(() => Math.max(1, Math.ceil(result.value.total / Math.max(1, result.value.page_size))))
const pageStart = computed(() => (result.value.page - 1) * result.value.page_size)
const maxWorkerShare = computed(() => Math.max(...result.value.worker_summaries.map(w => w.work_time_share || 0), 1))

function shareWidth(share: number | null | undefined) {
  if (share == null || !Number.isFinite(share) || share <= 0) return '0%'
  return `${Math.min(100, Math.round((share / maxWorkerShare.value) * 100))}%`
}

const taskPageButtons = computed(() => {
  const total = totalPages.value
  const current = result.value.page
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  const start = Math.max(1, Math.min(current - 2, total - 4))
  return Array.from({ length: 5 }, (_, i) => start + i)
})

const workerTaskTableColumns = [
  { key: 'c0', title: '', width: 48, align: 'center' as const, fixed: 'left' as const },
  { key: 'c1', title: '序号', width: 56, align: 'right' as const },
  { key: 'c2', className: 'code-column', title: '工程号', width: 76, align: 'left' as const },
  { key: 'c3', title: '船名', width: 160, align: 'left' as const },
  { key: 'c4', className: 'code-column', title: '分段名', width: 76, align: 'left' as const },
  { key: 'c5', className: 'code-column', title: '程序号', width: 160, align: 'left' as const },
  { key: 'c6', title: '切割长度（米）', width: 104, align: 'right' as const },
  { key: 'c7', title: '坡口长度（米）', width: 104, align: 'right' as const },
  { key: 'c8', title: '切割时长', width: 104, align: 'right' as const },
  { key: 'c9', title: '时间', width: 184, align: 'left' as const },
  { key: 'c10', title: '确认状态', width: 280, align: 'center' as const, fixed: 'right' as const },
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

  <!-- 管理端：全新统一 MES 布局 -->
  <div v-if="!isWorker" class="ws-page">
    <header class="ws-head">
      <div class="ws-head-left">
        <h1>车间报表</h1>
        <span v-if="appliedRangePill" class="ws-range-pill">
          <i aria-hidden="true" />
          {{ appliedRangePill }}
        </span>
      </div>
      <div class="ws-query-bar">
        <DualDateRangePicker
          v-model:start-date="filters.startDate"
          v-model:end-date="filters.endDate"
          :anchor-date="filters.reportDate"
          :disabled="loading"
          @apply="applyPeriod"
          @validation-error="error = $event"
        />
        <div class="ws-seg" role="group" aria-label="导出图表类型">
          <button
            v-for="opt in chartOptions"
            :key="opt.value"
            type="button"
            data-slot="ws-chart-type"
            :class="{ active: chartType === opt.value }"
            @click="changeChartType(opt.value)"
          >
            {{ opt.label }}
          </button>
        </div>
        <button
          type="button"
          data-slot="ws-submit"
          class="ws-btn is-primary"
          :disabled="loading"
          @click="submitFilters"
        >
          {{ loading && (!result.report || dateQueryDirty) ? '查询中' : dateQueryDirty ? '应用筛选' : result.report ? '更新报表' : '查询报表' }}
        </button>
        <div class="ws-export">
          <ReportExportMenu :disabled="loading || !result.report" :loading="exporting" @select="exportReport" />
        </div>
      </div>
    </header>

    <p v-if="dateQueryDirty && (!loading || result.report)" role="status" class="ws-pending-note">
      {{ result.report ? `草稿区间尚未应用，当前仍显示 ${appliedRangePill}` : '所选区间尚未成功查询' }}
    </p>
    <ReportDataStatus v-if="!error" status-only :meta="result.meta" />
    <ReportFeedback
      v-if="error && result.report"
      type="error"
      title="车间报表读取失败"
      :message="error"
      action-label="重新查询"
      dismissible
      @action="retryReport"
      @dismiss="error = ''"
    />

    <WorkshopMetrics :result="result" :loading="loading" />

    <WorkshopStructureCharts
      v-if="result.report"
      :total="result.total"
      :duration-distribution="result.duration_distribution || []"
      :status-distribution="result.status_distribution || []"
      :top-cut-length-tasks="result.top_cut_length_tasks || []"
    />

    <!-- 任务确认明细 -->
    <section class="ws-card" aria-label="区间车间报表">
      <div class="ws-card-head">
        <div class="ws-card-title">
          <h2>任务确认明细</h2>
          <span v-if="result.report" class="ws-card-count">{{ result.total }} 项</span>
          <span v-if="showDetailSummary" class="ws-scope-chip">{{ detailScopeLabel }} · 已确认 {{ result.confirmed_count }} 项</span>
        </div>
        <form class="ws-head-filters" @submit.prevent="submitFilters">
          <select
            v-model="filters.projectName"
            class="ws-filter-sel"
            aria-label="工程号筛选"
            :disabled="!result.report || loading"
            @change="submitFilters"
          >
            <option value="">全部工程</option>
            <option v-for="name in result.project_names" :key="name" :value="name">{{ name }}</option>
          </select>
          <div class="ws-seg is-sm" role="group" aria-label="确认状态筛选">
            <button type="button" data-slot="ws-status" :class="{ active: filters.confirmationStatus === 'all' }" :disabled="!result.report || loading" @click="selectStatus('all')">全部</button>
            <button type="button" data-slot="ws-status" :class="{ active: filters.confirmationStatus === 'unconfirmed' }" :disabled="!result.report || loading" @click="selectStatus('unconfirmed')">未确认</button>
            <button type="button" data-slot="ws-status" :class="{ active: filters.confirmationStatus === 'confirmed' }" :disabled="!result.report || loading" @click="selectStatus('confirmed')">已确认</button>
          </div>
          <Button v-if="appliedRouteState.taskId" variant="link" size="sm" type="button" :disabled="loading" @click="clearTaskLocation">清除定位 ({{ appliedRouteState.taskId }})</Button>
        </form>
      </div>

      <div v-if="loading && !result.report" class="ws-state">正在读取车间报表…</div>
      <div v-else-if="!result.report && error" class="ws-state is-error">
        <span>{{ error }}</span>
        <button type="button" data-slot="ws-retry" class="ws-btn" @click="retryReport">重新查询</button>
      </div>
      <div v-else-if="!result.items.length" class="ws-state">当前条件下暂无任务</div>
      <template v-else>
        <div class="ws-tbl-wrap">
          <table class="ws-dt is-tasks" aria-label="任务确认明细">
            <colgroup>
              <col style="width: 50px" />
              <col style="width: 94px" />
              <col style="width: 112px" />
              <col style="width: 64px" />
              <col style="width: 146px" />
              <col style="width: 118px" />
              <col style="width: 118px" />
              <col style="width: 84px" />
              <col style="width: 120px" />
              <col style="width: 220px" />
            </colgroup>
            <thead>
              <tr>
                <th class="idx">序号</th>
                <th>工程号</th>
                <th>船名</th>
                <th>分段</th>
                <th>程序号</th>
                <th class="num">切割长度（米）</th>
                <th class="num">坡口长度（米）</th>
                <th class="num">切割时长</th>
                <th>生产时间</th>
                <th>确认状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, rowIndex) in result.items" :key="row.task_id">
                <td class="idx">{{ pageStart + rowIndex + 1 }}</td>
                <td class="code">{{ row.project_code?.trim() || '--' }}</td>
                <td class="primary" :title="row.ship_no?.trim() || undefined">{{ row.ship_no?.trim() || '--' }}</td>
                <td class="code">{{ row.segment_name?.trim() || '--' }}</td>
                <td class="code" :title="display(row.program_no)">{{ display(row.program_no) }}</td>
                <td class="num strong">{{ number(row.cut_length) }}</td>
                <td class="num">{{ number(row.groove_length) }}</td>
                <td class="num">{{ duration(row.work_time) }}</td>
                <td :title="time(row.production_time)">{{ compactConfirmTime(row.production_time) }}</td>
                <td>
                  <div v-if="row.confirmed_by" class="ws-status-cell">
                    <span class="ws-pill-done"><i aria-hidden="true" />{{ row.confirmed_by }}</span>
                    <span class="ws-cf-time" :title="time(row.confirmed_at)">{{ compactConfirmTime(row.confirmed_at) }}</span>
                    <button
                      type="button"
                      data-slot="ws-correct"
                      class="ws-ghost-btn"
                      :disabled="loading || correction.saving"
                      @click="openCorrection(row)"
                    >
                      {{ isOwnConfirmation(row) ? '撤销' : '更正' }}
                    </button>
                  </div>
                  <span v-else class="ws-pill-pend"><i aria-hidden="true" />待确认</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="result.total > result.page_size" class="ws-pager">
          <span>第 {{ pageStart + 1 }}–{{ Math.min(pageStart + result.page_size, result.total) }} 条，共 {{ result.total }} 条</span>
          <div class="ws-pg-nav">
            <button type="button" data-slot="ws-page" class="ws-pg-btn" :disabled="result.page <= 1 || loading" aria-label="上一页" @click="changePage(result.page - 1)">‹</button>
            <button
              v-for="p in taskPageButtons"
              :key="p"
              type="button"
              data-slot="ws-page"
              class="ws-pg-btn"
              :class="{ active: p === result.page }"
              :disabled="loading"
              @click="changePage(p)"
            >
              {{ p }}
            </button>
            <button type="button" data-slot="ws-page" class="ws-pg-btn" :disabled="result.page >= totalPages || loading" aria-label="下一页" @click="changePage(result.page + 1)">›</button>
          </div>
        </div>
      </template>
    </section>

    <!-- 工人工时汇总 -->
    <section v-if="result.worker_summaries?.length" class="ws-card" aria-label="工人工时汇总">
      <div class="ws-card-head">
        <div class="ws-card-title">
          <h2>工人工时汇总</h2>
          <span class="ws-card-count">仅含已确认任务 · {{ result.worker_summaries.length }} 位工人</span>
        </div>
      </div>
      <div class="ws-tbl-wrap">
        <table class="ws-dt is-workers" aria-label="工人工时汇总表">
          <colgroup>
            <col style="width: 56px" />
            <col style="width: 96px" />
            <col style="width: 96px" />
            <col style="width: 100px" />
            <col style="width: 128px" />
            <col style="width: 108px" />
            <col style="width: 146px" />
            <col />
          </colgroup>
          <thead>
            <tr>
              <th class="idx">序号</th>
              <th>工号</th>
              <th>姓名</th>
              <th class="num">已确认任务</th>
              <th class="num">切割长度（米）</th>
              <th class="num">切割时长</th>
              <th class="num">工时占比</th>
              <th class="num">最后确认时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(worker, rowIndex) in result.worker_summaries" :key="worker.worker_id">
              <td class="idx">{{ rowIndex + 1 }}</td>
              <td class="code">{{ worker.company_no || '--' }}</td>
              <td class="primary">{{ worker.worker_name }}</td>
              <td class="num">{{ worker.confirmed_task_count }} 项</td>
              <td class="num strong">{{ number(worker.total_cut_length) }}</td>
              <td class="num">{{ duration(worker.total_work_time_seconds) }}</td>
              <td class="num">
                <span class="ws-share-cell">
                  <span class="ws-share-bar"><i :style="{ width: shareWidth(worker.work_time_share) }" /></span>
                  <span>{{ number(worker.work_time_share) }}%</span>
                </span>
              </td>
              <td class="num">{{ time(worker.last_confirmed_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 智能分析（与领导报表 100% 同格式同组件） -->
    <AnalysisPanel
      report-type="workshop"
      :report-date="appliedRouteState.startDate"
      :period-start="appliedRouteState.startDate"
      :period-end="appliedRouteState.endDate"
      :ready="analysisReady"
      :data-version="result.analysis_source_version || ''"
      :workshop-scope="workshopScope"
      :workshop-trend="result.trend || []"
      :workshop-report="result.report"
      :version-check-enabled="appliedRouteState.defaultView"
      :prefetch-latest="!queryDateRange(route.query)"
      @refresh-report="refreshAnalysisReport"
    />
  </div>

  <!-- 工人端：保持原有确认与批量勾选交互不变 -->
  <div v-else class="workshop-dashboard workshop-dashboard--worker">
    <section>
      <header class="workshop-heading">
        <h1>我的任务确认</h1>
        <span v-if="result.report">{{ reportPeriod }}</span>
      </header>
    </section>

    <div v-if="latestDate?.report_date === filters.reportDate && (latestDate.meta?.report_data.stale || latestDate.meta?.report_data.refresh_failed)" class="workshop-summary">
      最近生产日期
      <ReportDataStatus status-only :meta="latestDate.meta" />
    </div>
    <ReportFeedback
      v-if="error && result.report"
      type="error"
      title="任务操作未完成"
      :message="error"
      action-label="重新查询"
      dismissible
      @action="retryReport"
      @dismiss="error = ''"
    />

    <ReportTrendPanel
      class="workshop-panel"
      title="待确认任务表"
      note="只能确认尚未被其他工人确认的任务"
      :show-chart="false"
      :loading="loading"
      :has-data="result.items.length > 0"
      :empty="Boolean(result.report) && !result.items.length"
      :error="!result.report ? error : ''"
      loading-title="正在读取待确认任务"
      empty-title="当前没有待确认任务"
      empty-message="所选日期或筛选条件下没有需要展示的任务。"
      fit-table-content
      @retry="retryReport"
    >
      <template #summary>
        <form class="workshop-filters" @submit.prevent="applyTaskFilters">
          <Field orientation="vertical" v-slot="{ controlId }">
            <FieldLabel :for="controlId">生产日期</FieldLabel>
            <AppDatePicker :id="controlId" v-model="filters.reportDate" required />
          </Field>
          <Field orientation="vertical" v-slot="{ controlId }">
            <FieldLabel :for="controlId">工程号</FieldLabel>
            <AppSelect :id="controlId" v-model="filters.projectName" consistent-menu-width :disabled="!result.report"><option value="">全部</option><option v-for="name in result.project_names" :key="name" :value="name">{{ name }}</option></AppSelect>
          </Field>
          <Field orientation="vertical" v-slot="{ controlId }">
            <FieldLabel :for="controlId">确认状态</FieldLabel>
            <AppSelect :id="controlId" v-model="filters.confirmationStatus" :disabled="!result.report"><option value="all">全部</option><option value="unconfirmed">未确认</option><option value="confirmed">已确认</option></AppSelect>
          </Field>
          <Button variant="outline" type="submit" :disabled="loading || !filters.reportDate"><AppIcon name="search" size="14" tone="current" />{{ loading ? '筛选中' : '筛选明细' }}</Button>
        </form>
        <div v-if="result.report" class="workshop-report-state"><strong>{{ reportPeriod }} 车间报表</strong><span>生成人：{{ result.report.generated_by_name || '--' }} · 生成时间：{{ time(result.report.generated_at) }} · 总任务 {{ result.report.item_count }} 项 · 已确认 {{ result.report.confirmed_count }} 项</span></div>
        <div v-if="showDetailSummary" class="workshop-summary">当前结果 {{ result.total }} 项任务 · 已确认 {{ result.confirmed_count }} 项</div>
        <div v-if="result.report" class="workshop-batch-actions" :class="{ 'has-selection': selectedTaskCount }">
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
        <AppReportTable :columns="workerTaskTableColumns" :items="result.items" :total="result.total" :page="result.page" :page-size="result.page_size" @page="changePage" :row-key="row => row.task_id" :row-class-name="row => selectedTasks.has(row.task_id) ? 'selected' : ''" :loading="loading">
          <template #header-c0><Checkbox :model-value="someVisibleTasksSelected ? 'indeterminate' : allVisibleTasksSelected" :disabled="!selectableTasks.length || loading || batchConfirmation.saving" aria-label="全选当前页待确认任务" @update:model-value="toggleVisibleTasks($event === true)" /></template>
          <template #c0="{ row }"><div class="workshop-select-cell"><Checkbox :model-value="selectedTasks.has(row.task_id)" :disabled="Boolean(row.confirmed_by) || loading || batchConfirmation.saving" :aria-label="`选择任务 ${display(row.program_no)}`" @update:model-value="setTaskSelected(row, $event === true)" /></div></template>
          <template #c1="{ index: rowIndex }">{{ pageStart + rowIndex + 1 }}</template>
          <template #c2="{ row }">{{ row.project_code?.trim() || '--' }}</template>
          <template #c3="{ row }">{{ row.ship_no?.trim() || '--' }}</template>
          <template #c4="{ row }">{{ row.segment_name?.trim() || '--' }}</template>
          <template #c5="{ row }"><div class="program-cell" :title="display(row.program_no)">{{ display(row.program_no) }}</div></template>
          <template #c6="{ row }">{{ number(row.cut_length) }}</template>
          <template #c7="{ row }">{{ number(row.groove_length) }}</template>
          <template #c8="{ row }"><div class="duration-cell">{{ duration(row.work_time) }}</div></template>
          <template #c9="{ row }"><div class="time-cell">{{ time(row.production_time) }}</div></template>
          <template #c10="{ row }"><div class="confirm-cell"><div v-if="row.confirmed_by" class="confirmation-person"><StatusBadge class="confirmed-mark"><Check />{{ row.confirmed_by }}<small>{{ time(row.confirmed_at) }}</small></StatusBadge><Button variant="outline" v-if="isOwnConfirmation(row)" type="button" class="correction-button" :disabled="loading || correction.saving" @click="openCorrection(row)">撤销我的确认</Button></div><Button variant="outline" v-else type="button" :disabled="loading || batchConfirmation.saving" @click="openSingleConfirmation(row)">确认是我完成</Button></div></template>
          <template #empty>当前条件下暂无任务</template>
        </AppReportTable>
      </template>
    </ReportTrendPanel>
  </div>
</template>

<style scoped>
/* 管理端统一 MES 样式 */
.ws-page {
  --ws-card: light-dark(#ffffff, #1c1c1f);
  --ws-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --ws-tfoot: light-dark(#f9fafb, #222226);
  --ws-hover: light-dark(rgb(15 23 42 / .03), rgb(255 255 255 / .04));
  --ws-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --ws-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --ws-fg: light-dark(#111827, #f3f3f5);
  --ws-fg-2: light-dark(#374151, #d4d4d8);
  --ws-fg-3: light-dark(#525866, #9ca3af);
  --ws-teal: light-dark(#0d9488, #2dd4bf);
  --ws-teal-text: light-dark(#0f766e, #5eead4);
  --ws-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --ws-amber: light-dark(#d97706, #f59e0b);
  --ws-amber-text: light-dark(#b45309, #fbbf24);
  --ws-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .13));
  --ws-err-text: light-dark(#be123c, #fda4af);
  --ws-shadow-sm: light-dark(0 1px 2px rgb(15 23 42 / .025), 0 1px 2px rgb(0 0 0 / .26));

  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-size: 13.5px;
  color: var(--ws-fg);
  font-variant-numeric: tabular-nums lining-nums;
}

.ws-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.ws-head-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ws-head h1 { margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.02em; color: var(--ws-fg); }
.ws-range-pill {
  display: inline-flex; align-items: center; gap: 6px;
  height: 26px; padding: 0 10px; border-radius: 99px;
  background: var(--ws-slot); font-size: 12px; color: var(--ws-fg-2); font-weight: 500;
}
.ws-range-pill i { width: 6px; height: 6px; border-radius: 99px; background: var(--ws-teal); }
.ws-query-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.ws-seg { display: inline-flex; align-items: center; padding: 2px; border-radius: 8px; background: var(--ws-slot); gap: 1px; height: 30px; }
.ws-seg.is-sm { height: 28px; border-radius: 7px; }
.ws-seg button {
  appearance: none; border: 0; background: transparent; color: var(--ws-fg-2);
  font: inherit; font-size: 12px; font-weight: 500; height: 26px; padding: 0 9px; border-radius: 6px;
  cursor: pointer; white-space: nowrap;
}
.ws-seg.is-sm button { height: 24px; border-radius: 5.5px; }
.ws-seg button:hover:not(:disabled) { color: var(--ws-fg); }
.ws-seg button.active { background: var(--ws-card); color: var(--ws-fg); font-weight: 600; box-shadow: var(--ws-shadow-sm); }
.ws-seg button:disabled { opacity: .5; cursor: not-allowed; }

.ws-btn {
  appearance: none; border: 1px solid var(--ws-border-strong); background: var(--ws-card);
  color: var(--ws-fg); font: inherit; font-size: 12.5px; font-weight: 550;
  height: 30px; padding: 0 12px; border-radius: 8px;
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer; white-space: nowrap;
}
.ws-btn:hover:not(:disabled) { background: var(--ws-hover); }
.ws-btn.is-primary { background: var(--ws-fg); border-color: var(--ws-fg); color: light-dark(#ffffff, #141416); }
.ws-btn.is-primary:hover:not(:disabled) { opacity: .88; }
.ws-btn:disabled { opacity: .5; cursor: not-allowed; }
.ws-export { --control-height: 30px; min-width: 112px; }
.ws-pending-note { margin: 0; font-size: 12px; color: var(--ws-amber-text); font-weight: 550; }

.ws-card { background: var(--ws-card); border: 1px solid var(--ws-border); border-radius: 14px; box-shadow: var(--ws-shadow-sm); overflow: hidden; }
.ws-card-head { padding: 13px 18px; border-bottom: 1px solid var(--ws-border); display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.ws-card-title { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ws-card-head h2 { margin: 0; font-size: 15px; font-weight: 650; color: var(--ws-fg); letter-spacing: -0.01em; }
.ws-card-count { font-size: 12.5px; color: var(--ws-fg-3); font-weight: 500; }
.ws-scope-chip { font-size: 12px; color: var(--ws-teal-text); background: var(--ws-teal-soft); padding: 2px 8px; border-radius: 99px; font-weight: 550; }
.ws-head-filters { display: flex; align-items: center; gap: 8px; flex-wrap: nowrap; flex-shrink: 0; }
.ws-filter-sel {
  width: 116px;
  height: 28px; padding: 0 8px; border-radius: 7px; border: 1px solid var(--ws-border-strong);
  background: var(--ws-card); color: var(--ws-fg); font: inherit; font-size: 12px; font-weight: 500;
}
.ws-state { padding: 48px 20px; text-align: center; color: var(--ws-fg-3); font-size: 13px; display: flex; align-items: center; justify-content: center; gap: 12px; }
.ws-state.is-error { color: var(--ws-err-text); }

.ws-tbl-wrap { overflow-x: auto; }
.ws-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.ws-dt.is-tasks { min-width: 1126px; }
.ws-dt.is-workers { min-width: 780px; }
.ws-dt thead th {
  padding: 10px 12px; border-bottom: 1px solid var(--ws-border);
  text-align: left; font-size: 12px; font-weight: 600; color: var(--ws-fg-2);
  white-space: nowrap; background: var(--ws-tfoot);
}
.ws-dt th.num, .ws-dt td.num { text-align: right; }
.ws-dt th.idx, .ws-dt td.idx { text-align: center; padding-left: 14px; padding-right: 6px; color: var(--ws-fg-3); }
.ws-dt td.idx { font-size: 12.5px; }
.ws-dt th:last-child, .ws-dt td:last-child { padding-right: 18px; }
.ws-dt tbody td {
  height: 44px; padding: 0 12px; border-bottom: 1px solid var(--ws-border);
  color: var(--ws-fg-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.ws-dt tbody tr:last-child td { border-bottom: 0; }
.ws-dt tbody tr:hover td { background: var(--ws-hover); }
.ws-dt td.primary { color: var(--ws-fg); font-weight: 600; }
.ws-dt td.strong { color: var(--ws-fg); font-weight: 650; }
.ws-dt td.code { font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 12.5px; color: var(--ws-fg); }

.ws-status-cell { display: inline-flex; align-items: center; gap: 7px; white-space: nowrap; }
.ws-pill-done, .ws-pill-pend {
  display: inline-flex; align-items: center; gap: 5px;
  height: 22px; padding: 0 8px; border-radius: 99px; font-size: 12px; font-weight: 550;
}
.ws-pill-done { background: var(--ws-teal-soft); color: var(--ws-teal-text); }
.ws-pill-done i { width: 5.5px; height: 5.5px; border-radius: 99px; background: var(--ws-teal); }
.ws-pill-pend { background: var(--ws-amber-soft); color: var(--ws-amber-text); font-weight: 600; }
.ws-pill-pend i { width: 5.5px; height: 5.5px; border-radius: 99px; background: var(--ws-amber); }
.ws-cf-time { font-size: 12px; color: var(--ws-fg-3); }
.ws-ghost-btn {
  appearance: none; border: 1px solid var(--ws-border-strong); background: var(--ws-card);
  color: var(--ws-fg-2); font: inherit; font-size: 12px; font-weight: 500;
  height: 24px; padding: 0 8px; border-radius: 6px; cursor: pointer;
}
.ws-ghost-btn:hover:not(:disabled) { color: var(--ws-fg); background: var(--ws-hover); }
.ws-ghost-btn:disabled { opacity: .45; cursor: not-allowed; }

.ws-share-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.ws-share-bar { width: 48px; height: 4.5px; border-radius: 99px; background: var(--ws-slot); overflow: hidden; flex-shrink: 0; }
.ws-share-bar i { display: block; height: 100%; border-radius: 99px; background: var(--ws-teal); }
.ws-share-cell > span:last-child { min-width: 44px; text-align: right; color: var(--ws-fg); font-weight: 600; }

.ws-pager { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 18px; border-top: 1px solid var(--ws-border); font-size: 12px; color: var(--ws-fg-3); }
.ws-pg-nav { display: flex; gap: 3px; }
.ws-pg-btn {
  appearance: none; border: 1px solid transparent; background: transparent; color: var(--ws-fg-2);
  font: inherit; font-size: 12px; min-width: 26px; height: 26px; padding: 0 6px; border-radius: 6px; cursor: pointer;
}
.ws-pg-btn:hover:not(:disabled) { background: var(--ws-hover); color: var(--ws-fg); }
.ws-pg-btn.active { background: var(--ws-slot); border-color: var(--ws-border); color: var(--ws-fg); font-weight: 600; }
.ws-pg-btn:disabled { opacity: .35; cursor: not-allowed; }

/* 工人端原有样式 */
.workshop-heading { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); min-height: var(--control-height); }
.workshop-dashboard--worker .workshop-heading h1 { margin: 0; font-size: var(--font-title); font-weight: 600; }
.workshop-heading span { color: var(--text-color-3); font-size: var(--font-auxiliary); }
.workshop-filters { grid-template-columns: 1fr 1fr 1fr auto; gap: var(--space-4); padding: var(--space-4); border-bottom: var(--border-width) solid var(--theme-border-color); }
.workshop-filters > button { min-height: var(--control-height-action); display: flex; align-items: center; justify-content: center; gap: var(--gap-compact); padding: 0 15px; }
.workshop-report-state { margin: 0 var(--space-4) var(--space-2); padding: var(--space-2) 0; border: 0; font-size: var(--font-auxiliary); }
.workshop-report-state strong { font-size: var(--font-auxiliary); }
.workshop-summary { padding: 0 var(--space-4) var(--space-4); font-size: var(--font-auxiliary); }
:deep(.workshop-panel .report-trend-panel__table) { overflow-x: hidden; overflow-y: auto; border-color: var(--theme-border-color); border-radius: var(--radius-compact); }
.confirm-cell { white-space: nowrap; }
.confirmation-person { display: inline-flex; align-items: center; gap: var(--space-2); width: auto; }
.confirmed-mark { display: inline-flex; flex-direction: row; white-space: nowrap; color: rgb(var(--success-color)); }
.confirmed-mark small { margin: 0 0 0 var(--space-2); }
.workshop-batch-actions { margin: 0 var(--inset-compact) 9px; border: var(--border-width) solid var(--theme-border-color); border-radius: var(--radius-compact); }
@media (max-width: 900px) { .workshop-filters { grid-template-columns: 1fr 1fr; } }
@media (max-width: 560px) { .workshop-filters { grid-template-columns: 1fr; } }
</style>
