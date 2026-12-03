<script setup lang="ts">
import type { ExportFormat } from '../types/api'
import type { WeldingWorkpiecesReport } from '../api/generated/types.gen'
import type { WeldingQuery } from '../types/welding'
import { computed, onActivated, onBeforeUnmount, onDeactivated, reactive, ref, shallowRef, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { NButton, NInput, NInputNumber } from 'naive-ui'
import { reportAsyncError } from '../api/browserObservations.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL, REPORT_POLL_INTERVAL, REPORT_POLL_LIMIT } from '../api/reportRequests'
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
import WeldingWorkpieceJobsDrawer from '../components/WeldingWorkpieceJobsDrawer.vue'
import WeldingWorkpieceTable from '../components/WeldingWorkpieceTable.vue'
import { useReportExport } from '../composables/useReportExport'
import { deviceSelection } from '../state/devices.ts'
import { formatChineseDate } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import { selectedLineType } from '../utils/productionLines.ts'
import { queryDateRange, sameRouteQuery } from '../utils/reportRouteState.ts'
import { weldingProductionQuery, weldingRouteQuery } from '../utils/weldingRouteState.ts'
import { weldingDisplay, weldingTitles } from '../utils/weldingReport'

const kpis = [
  { key: 'weld_length_m', title: '焊接长度', unit: 'm', icon: 'ruler', color: 'primary' },
  { key: 'working_hours', title: '焊接时间', unit: 'h', icon: 'clock', color: 'warning' },
  { key: 'involved_part_count', title: '焊接件数', unit: '件', icon: 'grid', color: 'success' },
  { key: null, title: '等待时长', unit: '', icon: 'clock', color: 'info' },
] as const

const route = useRoute()
const router = useRouter()
const today = reportToday()
const routeValues = computed(() => weldingProductionQuery(route.query, today))
const draft = reactive({ ...routeValues.value })
const report = shallowRef<WeldingWorkpiecesReport | null>(null)
const activeQuery = computed(() => report.value?.query)
const selectedWorkpiece = shallowRef<{ serial: string; lineId: string; query: WeldingQuery }>()
const readState = shallowRef<'idle' | 'loading' | 'refreshing' | 'paging' | 'preparing'>('idle')
const loading = computed(() => readState.value !== 'idle')
const error = ref('')
const actionError = ref('')
const exportingCsv = ref(false)
const { exporting, error: exportError, progress: exportProgress, retryLabel, exportReport: queueReport, retryExport } =
  useReportExport('welding-report-history')
const sourceEnabled = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.enabled !== false)
let controller: AbortController | undefined
let exportController: AbortController | undefined
let appliedLine = ''
const pageActive = ref(true)
const auxiliary = shallowRef<{ lineId: string; projectNo: string; deviceNo: string; refresh: number }>()
function readAuxiliary(lineId: string, values: WeldingQuery, force: boolean) {
  const projectNo = values.project_no || ''
  const deviceNo = String(values.device_no ?? '')
  const previous = auxiliary.value
  if (force || previous?.lineId !== lineId || previous.projectNo !== projectNo || previous.deviceNo !== deviceNo) {
    auxiliary.value = { lineId, projectNo, deviceNo, refresh: force ? (previous?.refresh ?? 0) + 1 : previous?.refresh ?? 0 }
  }
}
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
watch(analysisScope, () => { selectedWorkpiece.value = undefined })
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
  if (!background) readAuxiliary(line, values, force)
  if (!background) refreshPollCount.value = 0
  controller?.abort()
  const run = ++generation
  controller = new AbortController()
  readState.value = background ? 'idle' : 'loading'
  if (!background && appliedLine === line && activeQuery.value
    && queryKey({ ...activeQuery.value, page: values.page }) === queryKey(values)) {
    readState.value = activeQuery.value.page === values.page ? 'refreshing' : 'paging'
  }
  error.value = ''
  failedRead = null
  try {
    const value = await getWeldingReport('workpieces', values, controller.signal, force,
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

function checkCurrentReport() {
  const values = activeQuery.value
  if (values && pageActive.value && appliedLine === deviceSelection.id && !loading.value) {
    load(values, false, false, true).catch(reportAsyncError)
  }
}

watch([pageActive, activeQuery], ([active, values], _previous, onCleanup) => {
  if (!active || values?.start !== today || values.end !== today || values.device_no != null || values.project_no) return
  const timer = setInterval(() => {
    if (document.visibilityState === 'visible') checkCurrentReport()
  }, REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL)
  onCleanup(() => clearInterval(timer))
})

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

function openWorkpiece(serial: string) {
  if (activeQuery.value && appliedLine === deviceSelection.id) {
    selectedWorkpiece.value = { serial, lineId: appliedLine, query: activeQuery.value }
  }
}

async function exportReport(format: ExportFormat | 'csv') {
  const values = activeQuery.value
  if (!values || exporting.value || exportingCsv.value) return
  if (format !== 'csv') {
    const { project_no, device_no, anomalies_only, sort_by, descending, start, end } = values
    return queueReport({
      report_type: 'welding', report_date: start, period_start: start, period_end: end,
      parameters: weldingQuery({ project_no, device_no, anomalies_only, sort_by, descending }),
    }, format)
  }
  exportController = new AbortController()
  exportingCsv.value = true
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
    exportingCsv.value = false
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
  if (!pageActive.value || (route.name && route.name !== 'welding-report')) return
  if (!sourceEnabled.value || selectedLineType(deviceSelection.items, deviceSelection.id) !== 'welding') {
    cancel()
    report.value = null
    auxiliary.value = undefined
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
watch(() => JSON.stringify([route.name, sourceEnabled.value, deviceSelection.id,
  selectedLineType(deviceSelection.items, deviceSelection.id), routeValues.value]), restoreRouteState, { immediate: true })
onActivated(() => {
  if (pageActive.value) return
  pageActive.value = true
  if (appliedLine === deviceSelection.id && activeQuery.value && queryKey(activeQuery.value) === queryKey(routeValues.value)) {
    load(routeValues.value, false, false, true).catch(reportAsyncError)
  } else restoreRouteState()?.catch(reportAsyncError)
})
onDeactivated(() => {
  pageActive.value = false
  selectedWorkpiece.value = undefined
  cancel()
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
          <ReportExportMenu :formats="['csv', 'html', 'pdf']" :disabled="!report || loading" :loading="exporting || exportingCsv" @select="exportReport" />
        </template>
      </StandardReportQuery>
    </section>
    <ReportFeedback v-if="!sourceEnabled" title="焊接数据库尚未启用" message="请先保存数据库连接参数并启用小组立焊接线。" action-label="配置数据库" @action="router.push('/admin/settings/database')" />
    <ReportFeedback v-else-if="error" type="error" title="焊接数据读取失败" :message="error" action-label="重试" @action="retryReport" />
    <ReportPanelState v-else-if="loading && !report" type="loading" class="card-wrapper" :title="readState === 'preparing' ? '后台正在准备焊接报表' : '正在读取焊接数据'" />
    <ReportFeedback v-if="exportError" type="error" title="导出未完成" :message="exportError" :action-label="retryLabel" dismissible @action="retryExport" @dismiss="exportError = ''" />
    <ReportFeedback v-else-if="exportProgress" title="导出报表" :message="exportProgress" />
    <ReportFeedback v-if="actionError" type="error" title="操作未完成" :message="actionError" dismissible @dismiss="actionError = ''" />
    <template v-if="report && activeQuery">
      <section class="welding-report-kpis" :aria-label="`区间汇总，${appliedLabel}`">
        <article v-for="card in kpis" :key="card.title" class="report-kpi-card"
          :style="{ '--kpi-color': `rgb(var(--${card.color}-color))`, '--kpi-soft': `rgb(var(--${card.color}-color) / .1)` }">
          <span class="report-kpi-card__icon"><AppIcon :name="card.icon" size="22" tone="current" /></span>
          <span class="welding-kpi-title">{{ card.title }}</span>
          <p class="welding-kpi-value">
            <strong>{{ card.key ? weldingDisplay(report.summary[card.key], card.key, 1) : '--' }}</strong>
            <small v-if="card.unit">{{ card.unit }}</small>
          </p>
        </article>
      </section>
    </template>
    <WeldingProductionCharts v-if="auxiliary" v-bind="auxiliary" :active="pageActive" :report="report" :today="today" />
    <template v-if="report && activeQuery">
      <ReportTrendPanel
        class="welding-results welding-report-panel"
        title="焊接工件明细"
        :show-chart="false"
        :height="report.items.length ? undefined : 128"
        :loading="report.items.length > 0 && updating"
        :has-data="report.items.length > 0"
        :empty="report.items.length === 0"
        empty-title="当前条件下暂无焊接工件"
        empty-message="可在上方调整日期、设备或项目。"
        retry-label=""
        fit-table-content
      >
        <template #actions>
          <span v-if="readState === 'preparing'" role="status">后台正在准备焊接报表</span>
          <div class="welding-history-actions">
            <RouterLink v-slot="{ href, navigate }" :to="{ name: 'welding-report-history' }" custom>
              <NButton tag="a" :href="href" type="primary" secondary size="tiny" class="welding-history-link" @click="navigate">
                <template #icon><AppIcon name="clock" :size="14" tone="current" /></template>
                生成与历史
              </NButton>
            </RouterLink>
            <ReportDataStatus v-if="report.meta.report_data" :meta="report.meta" :busy="loading" @refresh="read(activeQuery, true, false)" />
          </div>
        </template>
        <template #summary>
          <div class="welding-results-summary">
            <span>{{ appliedLabel }}</span>
            <span>{{ report.total }} 件工件 · {{ report.summary.job_count }} 条作业</span>
          </div>
        </template>
        <template #table>
          <WeldingWorkpieceTable :items="report.items" :total="report.total" :page="activeQuery.page" :page-size="activeQuery.page_size"
            @page="changePage" @open="openWorkpiece($event.serial_number)" />
        </template>
      </ReportTrendPanel>
    </template>
    <WeldingMonthlyTable v-if="auxiliary" class="welding-report-panel" v-bind="auxiliary" :active="pageActive" />
    <WeldingAnalysisPanel v-if="report" :key="analysisScope" :report="report" :line-id="appliedLine" :busy="loading" :active="pageActive" @refresh-report="checkCurrentReport" />
    <WeldingWorkpieceJobsDrawer v-if="selectedWorkpiece && selectedWorkpiece.lineId === deviceSelection.id"
      :key="selectedWorkpiece.serial" v-bind="selectedWorkpiece" @close="selectedWorkpiece = undefined" />
  </div>
</template>

<style scoped>
.welding-page { display:flex; flex-direction:column; gap:var(--space-4); min-width:0; }
.welding-page>.panel,.welding-page>.report-feedback { margin:0; }
.welding-report-kpis { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:var(--space-4); }
.welding-report-kpis .report-kpi-card { min-height:120px; }
.welding-kpi-title { color:var(--text-color-1); font-size:var(--font-kpi-label); font-weight:700; }
.welding-kpi-value { grid-column:1/-1; display:flex; align-items:baseline; gap:var(--space-2); margin:0; color:var(--text-color-1); }
.welding-kpi-value strong { font-size:var(--font-kpi-value); }
.welding-kpi-value small { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.welding-report-header { border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); background:linear-gradient(90deg,rgb(var(--container-bg-color) / .98),rgb(var(--container-bg-color) / .91) 39%,rgb(var(--container-bg-color) / .04) 72%),url('../assets/home-laser-cutting.webp') center 48%/cover no-repeat; box-shadow:var(--theme-shadow); }
@media (min-width:1181px) {
  /* Match the shared header's grid priority so the title takes only its natural width. */
  .welding-report-header.report-hero--query { grid-template-columns:max-content minmax(0,1fr)!important; }
}
.welding-report-panel { min-width:0; border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); box-shadow:var(--theme-shadow); }
.welding-report-panel :deep(.report-trend-panel__table) { border-radius:var(--card-radius); }
.welding-history-actions { margin-inline-start:auto; justify-content:flex-end; }
.welding-history-link :deep(.n-button__content) { color:inherit; font:inherit; }
.welding-results :deep(.report-trend-panel__content.is-obscured) { display:none; }
.welding-results :deep(.report-panel-state--empty) { margin:0; border:0; text-align:center; }
.welding-results :deep(.report-panel-state--empty .n-empty__description) { color:var(--text-color-2); font-weight:600; }
.welding-results :deep(.report-panel-state--empty .n-empty__extra) { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.welding-results-summary { display:flex; flex-wrap:wrap; justify-content:space-between; gap:var(--space-2) var(--space-4); }
.welding-results-summary { margin:0; padding:var(--space-3) var(--space-4) 0; color:var(--text-color-2); font-size:var(--font-auxiliary); }
</style>
