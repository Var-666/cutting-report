<script setup lang="ts">
import type { WeldingJobRow, WeldingPartRow, WeldingQuery, WeldingReport } from '../types/welding'
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NDrawer, NDrawerContent, NInput, NInputNumber } from 'naive-ui'
import { reportAsyncError } from '../api/browserObservations.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_POLL_INTERVAL, REPORT_POLL_LIMIT } from '../api/reportRequests'
import { downloadWelding, getWeldingReport, weldingQuery } from '../api/welding.ts'
import AppIcon from '../components/AppIcon.vue'
import AppSelect from '../components/AppSelect.vue'
import ReportDataStatus from '../components/ReportDataStatus.vue'
import ReportExportMenu from '../components/ReportExportMenu.vue'
import ReportFeedback from '../components/ReportFeedback.vue'
import ReportPanelState from '../components/ReportPanelState.vue'
import ReportTrendPanel from '../components/ReportTrendPanel.vue'
import StandardReportQuery from '../components/StandardReportQuery.vue'
import WeldingAnalysisPanel from '../components/WeldingAnalysisPanel.vue'
import WeldingMonthlyTable from '../components/WeldingMonthlyTable.vue'
import WeldingProductionCharts from '../components/WeldingProductionCharts.vue'
import WeldingRecord from '../components/WeldingRecord.vue'
import WeldingTable from '../components/WeldingTable.vue'
import { deviceSelection } from '../state/devices.ts'
import { formatChineseDate } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import { selectedLineType } from '../utils/productionLines.ts'
import { queryDateRange, sameRouteQuery } from '../utils/reportRouteState.ts'
import { weldingProductionQuery, weldingRouteQuery } from '../utils/weldingRouteState.ts'
import { weldingTitles } from '../utils/weldingReport'

const route = useRoute()
const router = useRouter()
const today = reportToday()
const routeValues = computed(() => weldingProductionQuery(route.query, today))
const draft = reactive({ ...routeValues.value })
const report = shallowRef<WeldingReport<'jobs'> | null>(null)
const activeQuery = computed(() => report.value?.query)
const readState = shallowRef<'idle' | 'loading' | 'refreshing' | 'preparing'>('idle')
const loading = computed(() => readState.value !== 'idle')
const error = ref('')
const actionError = ref('')
const exporting = ref(false)
const detailJob = shallowRef<WeldingJobRow | null>(null)
const copyStatus = shallowRef('')
const sourceEnabled = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.enabled !== false)
let controller: AbortController | undefined
let exportController: AbortController | undefined
let appliedLine = ''
let failedRead: { values: WeldingQuery; syncRoute: boolean } | null = null
let generation = 0
let pendingRead: { key: string; promise: Promise<void> } | undefined
let refreshTimer: ReturnType<typeof setTimeout> | undefined
const refreshPollCount = shallowRef(0)
const updating = computed(() => readState.value !== 'preparing' && !error.value && (loading.value
  || (report.value?.meta.report_data?.refreshing && refreshPollCount.value < REPORT_POLL_LIMIT)))

function queryKey(values: WeldingQuery) {
  return JSON.stringify([deviceSelection.id, weldingProductionQuery(weldingRouteQuery({}, values), today)])
}
const filtersDirty = computed(() => !queryDateRange({ start: draft.start, end: draft.end }) ||
  queryKey({ ...draft, page: 1 }) !== queryKey({ ...(activeQuery.value ?? routeValues.value), page: 1 }))
const analysisScope = computed(() => {
  const values = activeQuery.value
  return values ? JSON.stringify([appliedLine, values.start, values.end, String(values.device_no ?? ''), values.project_no || '']) : ''
})
const appliedLabel = computed(() => {
  const values = activeQuery.value
  if (!values) return ''
  const device = values.device_no ?? ''
  return [
    `${formatChineseDate(values.start)} 至 ${formatChineseDate(values.end)}`,
    device === '' ? '全部设备' : `设备 ${device}`,
    values.project_no ? `项目 ${values.project_no}` : '全部项目',
  ].join(' · ')
})

function read(values: WeldingQuery, force = false, syncRoute = true) {
  const key = queryKey(values)
  if (pendingRead?.key === key && !controller?.signal.aborted) return pendingRead.promise
  const promise = load(values, force, syncRoute).finally(() => {
    if (pendingRead?.promise === promise) pendingRead = undefined
  })
  pendingRead = { key, promise }
  return promise
}

async function load(values: WeldingQuery, force: boolean, syncRoute: boolean, background = false) {
  const line = deviceSelection.id
  clearTimeout(refreshTimer)
  if (!background) refreshPollCount.value = 0
  controller?.abort()
  const run = ++generation
  controller = new AbortController()
  readState.value = background ? 'idle' : 'loading'
  if (!background && appliedLine === line && activeQuery.value && queryKey(activeQuery.value) === queryKey(values)) {
    readState.value = 'refreshing'
  }
  error.value = ''
  failedRead = null
  try {
    const value = await getWeldingReport('jobs', values, controller.signal, force,
      {
        lineId: line,
        mode: background ? 'poll' : force ? 'refresh' : 'read',
        onPreparing: () => {
          if (!background && run === generation) readState.value = 'preparing'
        },
      })
    if (run !== generation || line !== deviceSelection.id || !sourceEnabled.value || selectedLineType(deviceSelection.items, line) !== 'welding') return
    report.value = value
    appliedLine = line
    const query = weldingRouteQuery(route.query, weldingProductionQuery(weldingRouteQuery({}, value.query), today))
    if (!background && !sameRouteQuery(query, route.query)) {
      if (syncRoute) await router.push({ query })
      else await router.replace({ query })
    }
    if (run === generation && value.meta.report_data?.refreshing && refreshPollCount.value < REPORT_POLL_LIMIT) {
      refreshPollCount.value += 1
      refreshTimer = setTimeout(() => {
        if (run === generation) load(values, false, false, true).catch(reportAsyncError)
      }, REPORT_POLL_INTERVAL)
    }
  } catch (caught) {
    const exception = toError(caught)
    if (run === generation && exception.name !== 'AbortError') {
      failedRead = { values, syncRoute }
      error.value = exception.code === 'snapshot_refresh_busy'
        ? '后台仍在准备焊接报表，已停止自动检查。'
        : exception.message
    }
  } finally {
    if (run === generation) readState.value = 'idle'
  }
}

function submit() {
  const range = queryDateRange({ start: draft.start, end: draft.end })
  if (!range) {
    actionError.value = '请选择有效日期区间，最长366天'
    return
  }
  actionError.value = ''
  return read({ ...draft, ...range, page: 1 }, !filtersDirty.value)
}

function retryReport() {
  return failedRead ? read(failedRead.values, true, failedRead.syncRoute) : submit()
}

function changePage(page: number) {
  if (activeQuery.value) return read({ ...activeQuery.value, page })
}

function openJob(row: WeldingJobRow | WeldingPartRow) {
  if ('weld_type_label' in row) detailJob.value = row
}

async function copySerial(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    copyStatus.value = '流水号已复制'
  } catch {
    copyStatus.value = '复制失败，请手动复制流水号。'
  }
}

async function exportReport(format: string) {
  const values = activeQuery.value
  if (!values || exporting.value) return
  exportController = new AbortController()
  exporting.value = true
  actionError.value = ''
  try {
    const { page: _page, page_size: _pageSize, ...filters } = values
    const query = new URLSearchParams(Object.entries({
      ...weldingQuery(filters), report_type: 'production', format,
    }).map(([key, value]) => [key, String(value)]))
    await downloadWelding(`/api/v1/welding/export?${query}`, `小组立焊接线-${weldingTitles.daily}-${values.start}-${values.end}.${format}`, exportController.signal)
  } catch (caught) {
    const exception = toError(caught)
    if (exception.name !== 'AbortError') actionError.value = exception.message
  } finally {
    exporting.value = false
  }
}

function cancel() {
  clearTimeout(refreshTimer)
  generation += 1
  readState.value = 'idle'
  controller?.abort()
  exportController?.abort()
}

function restoreRouteState() {
  if (!sourceEnabled.value || selectedLineType(deviceSelection.items, deviceSelection.id) !== 'welding') {
    cancel()
    report.value = null
    return
  }
  const values = routeValues.value
  const key = queryKey(values)
  const sameLine = appliedLine === deviceSelection.id
  if (sameLine && activeQuery.value && queryKey(activeQuery.value) === key) {
    error.value = ''
    if (pendingRead && pendingRead.key !== key) {
      controller?.abort()
      generation += 1
      readState.value = 'idle'
      Object.assign(draft, values)
    }
    return
  }
  if (pendingRead?.key === key && !controller?.signal.aborted) return
  if (!sameLine) {
    cancel()
    report.value = null
  }
  Object.assign(draft, values)
  return read(values, false, false)
}
watch(() => JSON.stringify([sourceEnabled.value, deviceSelection.id,
  selectedLineType(deviceSelection.items, deviceSelection.id), routeValues.value]), restoreRouteState, { immediate: true })
watch(() => activeQuery.value && queryKey(activeQuery.value), () => {
  detailJob.value = null
  copyStatus.value = ''
})
onBeforeUnmount(cancel)
</script>

<template>
  <div class="welding-page">
    <section class="page-hero report-hero report-hero--query welding-report-header">
      <div class="report-hero-copy"><h1>{{ weldingTitles.daily }}</h1></div>
      <StandardReportQuery
        v-if="sourceEnabled"
        v-model:start-date="draft.start"
        v-model:end-date="draft.end"
        class="report-hero-query"
        aria-label="焊接报表查询"
        :anchor-date="today"
        :loading="loading"
        :has-data="Boolean(report)"
        :date-dirty="filtersDirty"
        @submit="submit"
        @validation-error="actionError = $event"
      >
        <template #filters>
          <label class="standard-report-query__field">
            <span><AppIcon name="factory" size="13" tone="current" />设备</span>
            <NInputNumber v-if="report?.meta.pending_metrics?.device_directory" :value="draft.device_no === '' ? null : Number(draft.device_no)" :min="0" :step="1" aria-label="设备编号" @update:value="draft.device_no = $event ?? ''" />
            <AppSelect v-else v-model="draft.device_no" aria-label="设备">
              <option value="">全部设备</option>
              <option v-for="device in report?.meta.devices || []" :key="device" :value="device">设备 {{ device }}</option>
            </AppSelect>
          </label>
          <label class="standard-report-query__field">
            <span><AppIcon name="briefcase" size="13" tone="current" />项目号</span>
            <NInput v-model:value.trim="draft.project_no" :maxlength="255" placeholder="全部项目" :input-props="{ 'aria-label': '项目号' }" />
          </label>
        </template>
        <template #pending>筛选条件已修改，请查询报表</template>
        <template #export>
          <ReportExportMenu :formats="['csv', 'html', 'pdf']" :disabled="!report || loading" :loading="exporting" @select="exportReport" />
        </template>
      </StandardReportQuery>
    </section>
    <ReportFeedback v-if="!sourceEnabled" title="焊接数据库尚未启用" message="请先保存数据库连接参数并启用小组立焊接线。" action-label="配置数据库" @action="router.push('/admin/settings/database')" />
    <ReportFeedback v-else-if="error" type="error" title="焊接数据读取失败" :message="error" action-label="重试" @action="retryReport" />
    <ReportPanelState v-else-if="loading && !report" type="loading" class="card-wrapper" :title="readState === 'preparing' ? '后台正在准备焊接报表' : '正在读取焊接数据'" />
    <ReportFeedback v-if="actionError" type="error" title="操作未完成" :message="actionError" dismissible @dismiss="actionError = ''" />
    <template v-if="report && activeQuery">
      <WeldingProductionCharts v-if="report.total || report.daily.length" :report="report" />
      <ReportTrendPanel
        class="welding-results welding-report-panel"
        title="焊接作业明细"
        :show-chart="false"
        :loading="report.items.length > 0 && updating"
        :has-data="report.items.length > 0"
        :empty="report.items.length === 0"
        empty-title="当前条件下暂无焊接作业"
        empty-message="可调整日期、设备或项目后查询。"
        fit-table-content
        @retry="retryReport"
      >
        <template #actions>
          <span v-if="readState === 'preparing'" role="status">后台正在准备焊接报表</span>
          <ReportDataStatus v-if="report.meta.report_data" :meta="report.meta" :busy="loading" @refresh="read(activeQuery, true, false)" />
        </template>
        <template #summary>
          <div class="welding-results-summary">
            <span>{{ appliedLabel }}</span>
            <span>{{ report.total }} 条作业<span title="按已应用筛选范围内的有效工件流水号去重"> · 焊接件数 {{ report.summary.involved_part_count }} 件</span></span>
          </div>
          <p v-if="copyStatus" class="welding-copy-status" role="status">{{ copyStatus }}</p>
        </template>
        <template #table>
          <WeldingTable kind="jobs" production :items="report.items" :total="report.total" :page="activeQuery.page" :page-size="activeQuery.page_size" :loading="readState === 'loading'" @page="changePage" @detail="openJob" @copy="copySerial" />
        </template>
      </ReportTrendPanel>
      <WeldingMonthlyTable v-if="report.monthly?.length" class="welding-report-panel" :rows="report.monthly" :loading="readState === 'loading'" />
      <WeldingAnalysisPanel :key="analysisScope" :report="report" :line-id="appliedLine" :busy="loading" />
    </template>
    <NDrawer :show="Boolean(detailJob)" width="min(760px, 100vw)" aria-label="焊接作业详情" @update:show="value => { if (!value) detailJob = null }">
      <NDrawerContent title="焊接作业详情" closable>
        <WeldingRecord v-if="detailJob" kind="jobs" :row="detailJob" />
      </NDrawerContent>
    </NDrawer>
  </div>
</template>

<style scoped>
.welding-page { display:flex; flex-direction:column; gap:var(--space-4); min-width:0; }
.welding-page>.panel,.welding-page>.report-feedback { margin:0; }
.welding-report-header { border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); background:linear-gradient(90deg,rgb(var(--container-bg-color) / .98),rgb(var(--container-bg-color) / .91) 39%,rgb(var(--container-bg-color) / .04) 72%),url('../assets/home-laser-cutting.webp') center 48%/cover no-repeat; box-shadow:var(--theme-shadow); }
@media (min-width:1181px) {
  /* Match the shared header's grid priority so the title takes only its natural width. */
  .welding-report-header.report-hero--query { grid-template-columns:max-content minmax(0,1fr)!important; }
}
.welding-report-panel { min-width:0; border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); box-shadow:var(--theme-shadow); }
.welding-report-panel :deep(.report-trend-panel__table) { border-radius:var(--card-radius); }
.welding-results-summary { display:flex; flex-wrap:wrap; justify-content:space-between; gap:var(--space-2) var(--space-4); }
.welding-results-summary,.welding-copy-status { margin:0; padding:var(--space-3) var(--space-4) 0; color:var(--text-color-2); font-size:var(--font-auxiliary); }
</style>
