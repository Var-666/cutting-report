<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import ActionInput from '@/components/common/ActionInput.vue'
import NumberField from '@/components/common/NumberField.vue'
import { useReportLifecycle } from '../composables/useReportLifecycle'
import type { WeldingWorkpiecesReport } from '../api/generated/types.gen'
import type { WeldingQuery } from '../types/welding'
import { computed, defineAsyncComponent, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { reportAsyncError } from '../api/browserObservations.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL } from '../api/reportRequests'
import { weldingReportSource } from '../api/welding.ts'
import ProductionReportLayout from '@/components/reports/ProductionReportLayout.vue'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import WeldingAnalysisPanel from '@/components/welding/WeldingAnalysisPanel.vue'
import WeldingDailyWaitCard from '@/components/welding/WeldingDailyWaitCard.vue'
import WeldingMonthlyTable from '@/components/welding/WeldingMonthlyTable.vue'
import WeldingProductionCharts from '@/components/welding/WeldingProductionCharts.vue'
import WeldingWorkpieceResults from '@/components/welding/WeldingWorkpieceResults.vue'
import { useWeldingReportExport } from '../composables/useWeldingReportExport'
import { deviceSelection } from '../state/devices.ts'
import { session } from '../state/session'
import { formatChineseDate } from '../utils/dateDisplay'
import { useReportSeries } from '../composables/useReportSeries'
import { selectedLineType } from '../utils/productionLines.ts'
import { queryDateRange, sameRouteQuery } from '../utils/reportRouteState.ts'
import { weldingProductionQuery, weldingRouteQuery } from '../utils/weldingRouteState.ts'
import { weldingDisplay } from '../utils/weldingReport'

const kpis = [
  { key: 'involved_part_count', title: '焊接件数', unit: '件', icon: 'grid', color: 'info',
    detail: (summary: WeldingWorkpiecesReport['summary']) => `焊接作业 ${weldingDisplay(summary.job_count, 'job_count')} 条` },
  { key: 'weld_length_m', title: '焊接长度', unit: 'm', icon: 'ruler', color: 'length',
    detail: (summary: WeldingWorkpiecesReport['summary']) => summary.output_per_hour == null
      ? '单位工时产出未记录' : `单位工时产出 ${weldingDisplay(summary.output_per_hour, 'output_per_hour', 1)} m/h` },
  { key: 'working_hours', title: '焊接时间', unit: 'h', icon: 'clock', color: 'duration',
    detail: (summary: WeldingWorkpiecesReport['summary']) => `参与设备 ${weldingDisplay(summary.device_count, 'device_count')} 台` },
] as const

const WeldingWorkpieceJobsDrawer = defineAsyncComponent(() => import('@/components/welding/WeldingWorkpieceJobsDrawer.vue'))
const route = useRoute()
const router = useRouter()
const today = reportToday()
const routeValues = computed(() => weldingProductionQuery(route.query, today))
const draft = reactive({ ...routeValues.value })
const report = shallowRef<WeldingWorkpiecesReport | null>(null)
const activeQuery = computed(() => report.value?.query)
const selectedWorkpiece = shallowRef<{ serial: string; lineId: string; query: WeldingQuery; snapshotVersion?: string | null }>()
const manualRefresh = shallowRef(false)
const actionError = ref('')
const { exporting, exportError, retryLabel, exportReport, retryExport } =
  useWeldingReportExport(activeQuery)
const sourceEnabled = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.enabled !== false)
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
const requested = shallowRef<WeldingQuery>(routeValues.value)
const revision = ref(0)
let pushRoute = false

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

const available = computed(() => sourceEnabled.value && selectedLineType(deviceSelection.items, deviceSelection.id) === 'welding')
const { data, loading: fetching, error, refetch } = useReportSeries<WeldingWorkpiecesReport>(
  () => weldingReportSource('workpieces', requested.value, deviceSelection.id),
  () => revision.value, () => pageActive.value && available.value,
  ({ query }) => query.start === today && query.end === today && query.device_no == null && !query.project_no
    ? REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL : false,
)
const loading = computed(() => fetching.value && (manualRefresh.value || !data.value))

function read(values: WeldingQuery, force = false, syncRoute = true) {
  if (loading.value && queryKey(requested.value) === queryKey(values)) return
  pushRoute = syncRoute
  manualRefresh.value = force
  readAuxiliary(deviceSelection.id, values, force)
  if (force) revision.value++
  else if (error.value && queryKey(requested.value) === queryKey(values)) return refetch()
  requested.value = values
}

function checkCurrentReport(): boolean {
  if (!activeQuery.value || !pageActive.value || appliedLine !== deviceSelection.id || loading.value) return false
  if (queryKey(requested.value) !== queryKey(activeQuery.value)) return false
  refetch().catch(reportAsyncError)
  return true
}

function submit() {
  const range = queryDateRange({ start: draft.start, end: draft.end })
  if (!range) {
    actionError.value = '请选择有效日期区间，最长366天'
    return
  }
  actionError.value = ''
  const force = !filtersDirty.value
  const page = force ? activeQuery.value?.page ?? 1 : 1
  return read({ ...draft, ...range, page }, force)
}

function retryReport() {
  return read(requested.value, true, pushRoute)
}

function changePage(page: number) {
  if (activeQuery.value) return read({ ...activeQuery.value, page })
}

function openWorkpiece(serial: string) {
  if (activeQuery.value && appliedLine === deviceSelection.id) {
    selectedWorkpiece.value = { serial, lineId: appliedLine, query: activeQuery.value,
      snapshotVersion: report.value?.workpiece_snapshot_version }
  }
}

function refreshWorkpieceReport() {
  if (checkCurrentReport()) selectedWorkpiece.value = undefined
}

function restoreRouteState() {
  if (!pageActive.value || (route.name && route.name !== 'welding-report')) return
  if (!available.value || appliedLine !== deviceSelection.id) report.value = null
  if (!available.value) { auxiliary.value = undefined; return }
  const values = routeValues.value
  if (auxiliary.value?.lineId === deviceSelection.id && queryKey(requested.value) === queryKey(values)) return
  Object.assign(draft, values)
  pushRoute = false
  manualRefresh.value = false
  readAuxiliary(deviceSelection.id, values, false)
  requested.value = values
}
watch(() => JSON.stringify([route.name, available.value, deviceSelection.id, routeValues.value]), restoreRouteState, { immediate: true })
watch([data, fetching], async ([value, pending]) => {
  if (!pending) manualRefresh.value = false
  if (!pageActive.value || !available.value || !value || error.value) return
  appliedLine = deviceSelection.id
  if (pending) { report.value ??= value; return }
  report.value = value
  const query = weldingRouteQuery(route.query, weldingProductionQuery(weldingRouteQuery({}, value.query), today))
  if (!sameRouteQuery(query, route.query)) {
    if (pushRoute) await router.push({ query })
    else await router.replace({ query })
  }
}, { immediate: true })
useReportLifecycle(pageActive, restoreRouteState, () => { selectedWorkpiece.value = undefined })

</script>

<template>
  <ProductionReportLayout extended-query>
    <template #header>
      <StandardReportQuery
        v-if="sourceEnabled"
        v-model:start-date="draft.start"
        v-model:end-date="draft.end"
        class="report-hero-query"
        aria-label="焊接报表查询"
        :anchor-date="today"
        :loading="loading"
        :show-loading="!report" :has-data="Boolean(report)"
        :date-dirty="filtersDirty"
        @submit="submit"
        @validation-error="actionError = $event"
      >
        <template #filters>
          <Field class="standard-report-query__field" v-slot="{ controlId }">
            <FieldLabel :for="controlId"><AppIcon name="factory" size="13" tone="current" />设备</FieldLabel>
            <NumberField :id="controlId" v-if="report?.meta.pending_metrics?.device_directory" :model-value="draft.device_no === '' ? null : Number(draft.device_no)" :min="0" :step="1" aria-label="设备编号" @update:model-value="draft.device_no = $event ?? ''" />
            <AppSelect :id="controlId" class="system-code" v-else v-model="draft.device_no" aria-label="设备">
              <option value="">全部设备</option>
              <option v-for="device in report?.meta.devices || []" :key="device" :value="device">设备 {{ device }}</option>
            </AppSelect>
          </Field>
          <Field class="standard-report-query__field" v-slot="{ controlId }">
            <FieldLabel :for="controlId"><AppIcon name="briefcase" size="13" tone="current" />项目号</FieldLabel>
            <ActionInput :id="controlId" class="system-code" v-model.trim="draft.project_no" :maxlength="255" placeholder="全部项目" aria-label="项目号" />
          </Field>
        </template>
        <template #pending>{{ report ? `筛选条件已修改，仍显示上次结果（${appliedLabel}）` : '所选筛选条件尚未应用' }}</template>
        <template #export>
          <ReportExportMenu :disabled="!report || loading" :loading="exporting" @select="exportReport" />
        </template>
      </StandardReportQuery>
    </template>
    <template #feedback>
      <ReportFeedback v-if="!sourceEnabled" title="焊接数据库尚未启用" :message="session.user?.role === 'admin' ? '请先保存数据库连接参数并启用小组立焊接线。' : '请联系管理员启用焊接数据库后再查看。'" :action-label="session.user?.role === 'admin' ? '配置数据库' : undefined" @action="router.push('/admin/settings/database')" />
      <ReportFeedback v-else-if="error" type="error" title="焊接数据读取失败" :message="error" action-label="重试" @action="retryReport" />
      <ReportPanelState v-else-if="loading && !report" type="loading" class="rounded-xl border bg-card shadow-sm" title="正在读取焊接数据" />
      <ReportDataStatus v-if="sourceEnabled && !error" status-only :meta="report?.meta" />
      <ReportFeedback v-if="exportError" type="error" title="导出未完成" :message="exportError" :action-label="retryLabel" dismissible @action="retryExport" @dismiss="exportError = ''" />
      <ReportFeedback v-if="actionError" type="error" title="操作未完成" :message="actionError" dismissible @dismiss="actionError = ''" />
    </template>
    <template #metrics>
      <section v-if="report && activeQuery" class="report-kpi-grid welding-report-kpis" :aria-label="`焊接生产指标，${appliedLabel}`">
        <HomeKpiCard v-for="card in kpis" :key="card.key" variant="report" :trend-label="card.detail(report.summary)"
          :series="report.daily.map(day => day[card.key])"
          :title="card.title" :icon="card.icon" :color="`rgb(var(--${card.color}-color))`"
          :value="weldingDisplay(report.summary[card.key], card.key, card.key === 'involved_part_count' ? 0 : 1)" :unit="card.unit" />
        <WeldingDailyWaitCard v-if="auxiliary" :line-id="appliedLine" :day="activeQuery.end" :devices="report.meta.devices"
          :refresh="auxiliary.refresh" :active="pageActive" />
      </section>
    </template>
    <template #trends>
      <WeldingProductionCharts v-if="auxiliary" v-bind="auxiliary" :active="pageActive" :report="report" :applied-label="appliedLabel" :today="today" />
    </template>
    <template #details>
      <WeldingWorkpieceResults v-if="report && activeQuery"
        :report="report" :applied-label="appliedLabel" :updating="loading && manualRefresh"
        @page="changePage" @open="openWorkpiece" />
    </template>
    <template #monthly>
      <WeldingMonthlyTable v-if="auxiliary" v-bind="auxiliary" :active="pageActive" />
    </template>
    <template #analysis>
      <WeldingAnalysisPanel v-if="report" :key="analysisScope" :report="report" :line-id="appliedLine" :busy="loading" :active="pageActive" @refresh-report="checkCurrentReport" />
    </template>
  </ProductionReportLayout>
  <WeldingWorkpieceJobsDrawer v-if="selectedWorkpiece && selectedWorkpiece.lineId === deviceSelection.id"
    :key="selectedWorkpiece.serial" v-bind="selectedWorkpiece" :report-busy="loading"
    @close="selectedWorkpiece = undefined" @refresh-report="refreshWorkpieceReport" />
</template>
