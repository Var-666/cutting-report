<script setup lang="ts">
import type { WeldingQuery, WeldingReport } from '../types/welding'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NInput, NInputNumber } from 'naive-ui'
import { reportAsyncError } from '../api/browserObservations.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_POLL_INTERVAL, REPORT_POLL_LIMIT } from '../api/reportRequests'
import { downloadWelding, getWeldingReport, weldingQuery } from '../api/welding.ts'
import AppSelect from '../components/AppSelect.vue'
import ReportDataStatus from '../components/ReportDataStatus.vue'
import ReportExportMenu from '../components/ReportExportMenu.vue'
import ReportFeedback from '../components/ReportFeedback.vue'
import ReportPanelState from '../components/ReportPanelState.vue'
import ReportPeriodPicker from '../components/ReportPeriodPicker.vue'
import WeldingChart from '../components/WeldingChart.vue'
import WeldingDailyJobs from '../components/WeldingDailyJobs.vue'
import WeldingTable from '../components/WeldingTable.vue'
import { useReportChartTheme } from '../composables/useReportChartTheme'
import { deviceSelection } from '../state/devices.ts'
import { formatChineseDate } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import { selectedLineType } from '../utils/productionLines.ts'
import { queryDateRange, sameRouteQuery } from '../utils/reportRouteState.ts'
import { weldingTrendOption } from '../utils/weldingChartOptions'
import { weldingProductionQuery, weldingRouteQuery } from '../utils/weldingRouteState.ts'
import { weldingTitles } from '../utils/weldingReport'

const route = useRoute()
const router = useRouter()
const today = reportToday()
const routeValues = computed(() => weldingProductionQuery(route.query, today))
const draft = reactive({ ...routeValues.value })
const report = ref<WeldingReport<'daily'> | null>(null)
const activeQuery = computed(() => report.value?.query)
const loading = ref(false)
const error = ref('')
const actionError = ref('')
const exporting = ref(false)
const trendOpen = ref(false)
const dayQuery = ref<WeldingQuery | null>(null)
const { colors } = useReportChartTheme(() => {})
const dailyTrend = computed(() => report.value?.daily || [])
const trendOption = computed(() => weldingTrendOption(dailyTrend.value, colors.value.primary, colors.value.secondary, 'involved_part_count'))
const sourceEnabled = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.enabled !== false)
let controller: AbortController | undefined
let exportController: AbortController | undefined
let appliedLine = ''
let failedRead: { values: WeldingQuery; syncRoute: boolean } | null = null
let generation = 0
let pendingRead: { key: string; promise: Promise<void> } | undefined
let refreshTimer: ReturnType<typeof setTimeout> | undefined
let refreshPollCount = 0

function queryKey(values: WeldingQuery) {
  return JSON.stringify([deviceSelection.id, weldingProductionQuery(weldingRouteQuery({}, values), today)])
}
const filtersDirty = computed(() => !queryDateRange({ start: draft.start, end: draft.end }) ||
  queryKey({ ...draft, page: 1 }) !== queryKey({ ...(activeQuery.value ?? routeValues.value), page: 1 }))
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
  if (!background) refreshPollCount = 0
  controller?.abort()
  const run = ++generation
  controller = new AbortController()
  loading.value = !background
  error.value = ''
  failedRead = null
  try {
    const value = await getWeldingReport('daily', { ...values, group_by_project: true }, controller.signal, force,
      { lineId: line, mode: background ? 'poll' : force ? 'refresh' : 'read' })
    if (run !== generation || line !== deviceSelection.id || !sourceEnabled.value || selectedLineType(deviceSelection.items, line) !== 'welding') return
    report.value = value
    appliedLine = line
    const query = weldingRouteQuery(route.query, weldingProductionQuery(weldingRouteQuery({}, value.query), today))
    if (!background && !sameRouteQuery(query, route.query)) {
      if (syncRoute) await router.push({ query })
      else await router.replace({ query })
    }
    if (run === generation && value.meta.report_data?.refreshing && refreshPollCount < REPORT_POLL_LIMIT) {
      refreshPollCount += 1
      refreshTimer = setTimeout(() => {
        if (run === generation) load(values, false, false, true).catch(reportAsyncError)
      }, REPORT_POLL_INTERVAL)
    }
  } catch (caught) {
    const exception = toError(caught)
    if (run === generation && exception.name !== 'AbortError') {
      failedRead = { values, syncRoute }
      error.value = exception.message
    }
  } finally {
    if (run === generation) loading.value = false
  }
}

function submit() {
  const range = queryDateRange({ start: draft.start, end: draft.end })
  if (!range) {
    actionError.value = '请选择有效日期区间，最长366天'
    return
  }
  actionError.value = ''
  return read({ ...draft, ...range, page: 1 }, true)
}

function retryReport() {
  return failedRead ? read(failedRead.values, true, failedRead.syncRoute) : submit()
}

function changePage(page: number) {
  if (activeQuery.value) return read({ ...activeQuery.value, page })
}

function openDay(date: string) {
  const scope = activeQuery.value
  if (!scope) return
  dayQuery.value = { start: date, end: date, device_no: scope.device_no, project_no: scope.project_no, page_size: 10 }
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
      ...weldingQuery(filters), group_by_project: true, report_type: 'daily', format,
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
  controller?.abort()
  exportController?.abort()
}

function restoreRouteState() {
  if (!sourceEnabled.value || selectedLineType(deviceSelection.items, deviceSelection.id) !== 'welding') {
    cancel()
    loading.value = false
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
      loading.value = false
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
watch([
  () => activeQuery.value?.start, () => activeQuery.value?.end,
  () => activeQuery.value?.device_no, () => activeQuery.value?.project_no,
  () => deviceSelection.id,
], () => { dayQuery.value = null })
onBeforeUnmount(cancel)
</script>

<template>
  <div class="welding-page">
    <section class="page-hero report-hero report-hero--query welding-report-header">
      <div class="report-hero-copy"><h1>{{ weldingTitles.daily }}</h1></div>
      <form v-if="sourceEnabled" class="report-hero-query welding-query-form" aria-label="焊接报表查询" :aria-busy="loading" @submit.prevent="submit">
        <div class="welding-filters">
          <ReportPeriodPicker v-model:start-date="draft.start" v-model:end-date="draft.end" :anchor-date="today" :disabled="loading" @apply="submit" @validation-error="actionError = $event" />
          <label>
            <span>设备</span>
            <NInputNumber v-if="report?.meta.pending_metrics?.device_directory" size="large" :value="draft.device_no === '' ? null : Number(draft.device_no)" :min="0" :step="1" aria-label="设备编号" @update:value="draft.device_no = $event ?? ''" />
            <AppSelect v-else v-model="draft.device_no" size="large" aria-label="设备">
              <option value="">全部设备</option>
              <option v-for="device in report?.meta.devices || []" :key="device" :value="device">设备 {{ device }}</option>
            </AppSelect>
          </label>
          <label>
            <span>项目号</span>
            <NInput v-model:value.trim="draft.project_no" size="large" :maxlength="255" placeholder="全部项目" />
          </label>
        </div>
        <div class="welding-filter-actions">
          <NButton attr-type="submit" type="primary" :loading="loading" :disabled="loading">查询报表</NButton>
          <ReportExportMenu :formats="['csv', 'html', 'pdf']" :disabled="!report || loading" :loading="exporting" @select="exportReport" />
        </div>
        <p v-if="filtersDirty && !loading" class="welding-query-pending" role="status">筛选条件已修改，请查询报表</p>
      </form>
    </section>
    <ReportFeedback v-if="!sourceEnabled" title="焊接数据库尚未启用" message="请先保存数据库连接参数并启用小组立焊接线。" action-label="配置数据库" @action="router.push('/admin/settings/database')" />
    <ReportFeedback v-else-if="error" type="error" title="焊接数据读取失败" :message="error" action-label="重试" @action="retryReport" />
    <ReportPanelState v-else-if="loading && !report" type="loading" class="card-wrapper" title="正在读取焊接数据" />
    <ReportFeedback v-if="actionError" type="error" title="操作未完成" :message="actionError" dismissible @dismiss="actionError = ''" />
    <section v-if="report && activeQuery" class="panel welding-results" aria-label="焊接生产统计">
      <div class="welding-results-header">
        <span>{{ appliedLabel }} · {{ report.total }} 条记录</span>
        <div class="welding-results-actions">
          <ReportDataStatus v-if="report.meta.report_data" :meta="report.meta" :busy="loading" @refresh="read(activeQuery, true, false)" />
          <NButton size="small" :aria-expanded="trendOpen" aria-controls="welding-daily-trend" @click="trendOpen = !trendOpen">
            {{ trendOpen ? '收起趋势图' : '查看趋势图' }}
          </NButton>
        </div>
      </div>
      <div v-show="trendOpen" id="welding-daily-trend" class="welding-trend">
        <template v-if="trendOpen">
          <WeldingChart v-if="dailyTrend.length" :option="trendOption" label="每日焊接长度与焊接件数趋势" />
          <ReportPanelState v-else title="当前条件暂无趋势数据" message="可调整日期、设备或项目后查询。" />
        </template>
      </div>
      <WeldingTable kind="projectDaily" :items="report.items" :total="report.total" :page="activeQuery.page" :page-size="activeQuery.page_size" :loading="loading" @page="changePage" @day="openDay" />
      <p class="welding-results-note">焊接件数按当天项目内有效工件流水号去重。焊接时间和等待时长的统计口径及数据来源待核实。</p>
    </section>
    <WeldingDailyJobs :query="dayQuery" :line-id="deviceSelection.id" @close="dayQuery = null" />
  </div>
</template>

<style scoped>
.welding-page { display:flex; flex-direction:column; gap:var(--space-4); min-width:0; }
.welding-page>.panel,.welding-page>.report-feedback { margin:0; }
.welding-report-header { border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); background:linear-gradient(90deg,rgb(var(--container-bg-color) / .98),rgb(var(--container-bg-color) / .91) 39%,rgb(var(--container-bg-color) / .04) 72%),url('../assets/home-laser-cutting.webp') center 48%/cover no-repeat; box-shadow:var(--theme-shadow); }
.welding-query-form { display:grid; gap:var(--space-3); container-type:inline-size; }
.welding-filters { display:grid; grid-template-columns:minmax(0,2fr) repeat(2,minmax(0,1fr)); gap:var(--space-3); align-items:end; }
.welding-filters>* { min-width:0; }
.welding-filters :deep(.report-period-picker) { grid-column:auto; }
.welding-filters label { display:flex; flex-direction:column; gap:var(--space-2); }
.welding-filters label>span { color:rgb(var(--info-color)); font-size:var(--font-control); font-weight:700; line-height:16px; }
.welding-filter-actions { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:var(--space-2); }
.welding-filter-actions>.report-export-menu { width:132px; }
.welding-filter-actions>.n-button { height:var(--control-height); }
.welding-query-pending { margin:0; color:rgb(var(--warning-color)); font-size:var(--font-auxiliary); }
.welding-results { min-width:0; border:1px solid var(--theme-border-color); border-radius:var(--report-panel-radius); box-shadow:var(--theme-shadow); }
.welding-results-header { display:flex; flex-wrap:wrap; gap:var(--space-2) var(--space-4); align-items:center; justify-content:space-between; padding:var(--space-3) var(--space-4); }
.welding-results-header,.welding-results-note { color:var(--text-color-2); font-size:var(--font-auxiliary); }
.welding-results-actions { min-width:0; display:flex; flex-wrap:wrap; align-items:center; gap:var(--space-2); }
.welding-trend { min-width:0; padding:var(--space-2) var(--space-2) var(--space-3); }
.welding-results-note { margin:0; padding:var(--space-3) var(--space-4); }
@container (max-width:580px) {
  .welding-filters { grid-template-columns:minmax(0,1fr); }
}
@media (max-width:720px) {
  .welding-report-header { background:linear-gradient(90deg,rgb(var(--container-bg-color) / .97),rgb(var(--container-bg-color) / .89)),url('../assets/home-laser-cutting.webp') center/cover; }
}
</style>
