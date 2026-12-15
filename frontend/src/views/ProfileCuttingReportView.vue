<script setup lang="ts">
import { computed, h, reactive, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NAlert, NTag } from 'naive-ui'
import type { DataTableBaseColumn } from 'naive-ui'
import type { ProfileCuttingLot, ProfileCuttingReport } from '../api/generated/types.gen'
import { getProfileCuttingReport } from '../api/profileCutting.ts'
import { reportToday } from '../api/reportDates.ts'
import { pollReportUpdates, type ReportReadMode } from '../api/reportRequests.ts'
import AppReportTable from '../components/AppReportTable.vue'
import ProductionReportLayout from '../components/ProductionReportLayout.vue'
import HomeKpiCard from '../components/HomeKpiCard.vue'
import ProfileCuttingAnalysisPanel from '../components/ProfileCuttingAnalysisPanel.vue'
import ProfileCuttingMonthly from '../components/ProfileCuttingMonthly.vue'
import ProfileCuttingTrend from '../components/ProfileCuttingTrend.vue'
import ReportDataStatus from '../components/ReportDataStatus.vue'
import ReportPanelState from '../components/ReportPanelState.vue'
import ReportTrendPanel from '../components/ReportTrendPanel.vue'
import StandardReportQuery from '../components/StandardReportQuery.vue'
import { useDeviceSwitchQuery } from '../composables/useDeviceSwitchQuery.ts'
import { deviceSelection } from '../state/devices.ts'
import { throwIfAborted } from '../utils/abort.ts'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { toError } from '../utils/errors.ts'
import { mergeOwnedQuery, queryDateRange, queryPositiveInteger, sameRouteQuery } from '../utils/reportRouteState.ts'

const route = useRoute()
const router = useRouter()
const reportPath = route.path
const activeLine = computed(() => deviceSelection.items.find(
  line => line.id === deviceSelection.id && line.type === 'profile_cutting',
))
const today = reportToday()
const datesFromRoute = () => queryDateRange(route.query) ?? { start: today, end: today }
const draft = reactive(datesFromRoute())
const filters = shallowRef<{ start: string; end: string; page: number; mode: ReportReadMode }>({
  ...draft, page: queryPositiveInteger(route.query.page), mode: 'read',
})
const monthlyRevision = shallowRef(0)
const report = shallowRef<ProfileCuttingReport | null>(null)
const loading = shallowRef(false)
const preparing = shallowRef(false)
const error = shallowRef('')
const updating = computed(() => loading.value || Boolean(report.value?.meta.report_data.refreshing && !error.value))
const appliedPeriod = computed(() => {
  const value = report.value
  return !value ? '' : value.start === value.end ? value.start : `${value.start} 至 ${value.end}`
})
const datesChanged = computed(() => draft.start !== report.value?.start || draft.end !== report.value.end)
let displayedLineId: string | undefined
let writtenQueryPath = ''

useDeviceSwitchQuery('profile-cutting-report', () => ({
  start: report.value?.start, end: report.value?.end, page: undefined,
}))

watch(() => route.fullPath, path => {
  const internal = path === writtenQueryPath
  writtenQueryPath = ''
  if (internal || route.path !== reportPath) return
  const { start, end } = datesFromRoute()
  const page = queryPositiveInteger(route.query.page)
  if (start === filters.value.start && end === filters.value.end && page === filters.value.page) return
  Object.assign(draft, { start, end })
  filters.value = { start, end, page, mode: 'read' }
})

watch([activeLine, filters], async ([line, query], _previous, onCleanup) => {
  if (displayedLineId !== line?.id) report.value = null
  error.value = ''
  preparing.value = false
  loading.value = Boolean(line?.enabled)
  if (!line?.enabled) return
  const controller = new AbortController()
  const signal = controller.signal
  onCleanup(() => controller.abort())
  try {
    const result = await getProfileCuttingReport(line.id, query, {
      signal, mode: query.mode, onPreparing: () => { if (!signal.aborted) preparing.value = true },
    })
    if (signal.aborted) return
    const lastPage = Math.max(1, Math.ceil(result.total / result.page_size))
    if (query.page > lastPage) {
      filters.value = { ...query, page: lastPage, mode: 'read' }
      return
    }
    report.value = result
    displayedLineId = line.id
    loading.value = false
    preparing.value = false
    const appliedQuery = mergeOwnedQuery(route.query, ['start', 'end', 'page'], {
      start: result.start, end: result.end, page: result.page > 1 ? result.page : undefined,
    })
    if (route.path === reportPath && !sameRouteQuery(route.query, appliedQuery)) {
      writtenQueryPath = router.resolve({ query: appliedQuery }).fullPath
      await router.replace({ query: appliedQuery })
    }
    throwIfAborted(signal)
    await pollReportUpdates(result, () => getProfileCuttingReport(line.id, query, { signal, mode: 'poll' }),
      value => { report.value = value }, signal)
  } catch (cause) {
    if (!controller.signal.aborted) error.value = toError(cause).message
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

function submit() {
  if (draft.start === filters.value.start && draft.end === filters.value.end) reload()
  else filters.value = { ...draft, page: 1, mode: 'read' }
}

function changePage(page: number) {
  if (loading.value || !report.value) return
  filters.value = { start: report.value.start, end: report.value.end, page, mode: 'read' }
}

function reload() {
  filters.value = { ...filters.value, mode: 'refresh' }
  monthlyRevision.value += 1
}

function refreshAnalysisSource() {
  const value = report.value
  if (loading.value || !value || filters.value.start !== value.start || filters.value.end !== value.end) return
  filters.value = { ...filters.value, mode: 'reload' }
}

const metrics = computed(() => {
  const summary = report.value?.summary
  return [
    { title: '完工原料份数', value: summary?.lot_count ?? null, unit: '份', icon: 'tasks', color: 'rgb(var(--info-color))' },
    { title: '切割长度', value: summary?.cut_length_m ?? null, unit: '米', precision: 3, icon: 'ruler', color: 'rgb(var(--primary-color))' },
    { title: '套料零件数', value: summary?.part_count ?? null, unit: '件', icon: 'grid', color: 'rgb(var(--success-color))' },
    { title: '开孔数', value: summary?.hole_count ?? null, unit: '个', icon: 'chart', color: 'rgb(var(--warning-color))' },
  ]
})

const columns: DataTableBaseColumn<ProfileCuttingLot>[] = [
  { key: 'ship_name', title: '船名', render: row => row.ship_name ?? '—' },
  { key: 'ship_no', title: '船号', render: row => row.ship_no ?? '—' },
  { key: 'section_no', title: '分段号', render: row => row.section_no ?? '—' },
  { key: 'task_names', title: '任务名称', render: row => row.task_names.join('、') || '—' },
  { key: 'started_at', title: '开始时间（北京时间）', render: row => formatChineseDateTime(row.started_at, '—') },
  { key: 'completed_at', title: '结束时间（北京时间）', render: row => formatChineseDateTime(row.completed_at) },
  { key: 'part_count', title: '套料零件数（件）', align: 'right', render: row => row.part_count ?? '—' },
  { key: 'cut_length_m', title: '切割长度（米）', align: 'right', render: row => row.cut_length_m?.toFixed(3) ?? '—' },
  { key: 'hole_count', title: '开孔数（个）', align: 'right', render: row => row.hole_count ?? '—' },
  { key: 'review', title: '数据状态', align: 'center', render: row => row.needs_review
    ? h(NTag, { type: 'warning', size: 'small', bordered: false }, () => '待核对')
    : '正常' },
]
</script>

<template>
  <ProductionReportLayout>
    <template #header>
      <StandardReportQuery v-if="activeLine?.enabled" v-model:start-date="draft.start" v-model:end-date="draft.end"
        class="report-hero-query" aria-label="型材切割查询条件" :anchor-date="today" :loading="loading"
        :has-data="Boolean(report)" :date-dirty="datesChanged" :applied-range="appliedPeriod" period-only @submit="submit" />
    </template>
    <template #feedback>
      <ReportPanelState v-if="!activeLine?.enabled" title="型材切割产线不可用" message="请在数据库配置中核对型材切割数据源是否已启用。" />
      <template v-else>
        <ReportPanelState v-if="error" type="error" title="读取型材切割报表失败" :message="error"
          action-label="重试" @action="reload" />
        <ReportPanelState v-else-if="loading && !report" type="loading"
          :title="preparing ? '后台正在准备型材切割报表…' : '正在读取型材切割报表…'" />

        <ReportDataStatus v-if="!error" status-only :meta="report?.meta" />
      </template>
    </template>
    <template v-if="activeLine?.enabled && report" #metrics>
      <section class="report-kpi-grid" aria-label="型材切割汇总">
        <HomeKpiCard v-for="metric in metrics" :key="metric.title" v-bind="metric" variant="report" trend-label="" />
      </section>
      <NAlert v-if="report.summary.review_count" type="warning" :bordered="false">
        {{ report.summary.review_count }} 份原料有待核对指标，对应数值暂缓计入汇总。
      </NAlert>
    </template>
    <template v-if="activeLine?.enabled && report" #trends>
      <div class="report-chart-pair">
        <ProfileCuttingTrend kind="production" :applied-period="appliedPeriod" :rows="report.trend" :hourly="report.granularity === 'hour'" :busy="updating" />
        <ProfileCuttingTrend kind="processing" :applied-period="appliedPeriod" :rows="report.trend" :hourly="report.granularity === 'hour'" :busy="updating" />
      </div>
    </template>
    <template v-if="activeLine?.enabled && report" #details>
      <ReportTrendPanel title="套料生产明细" :subtitle="appliedPeriod" :show-chart="false" fit-table-content
        :height="report.items.length ? 0 : 128" :has-data="report.items.length > 0"
        :empty="!report.items.length" empty-title="所选日期内暂无完工记录" retry-label="">
        <template #table>
          <AppReportTable :items="report.items" :columns="columns" :row-key="row => row.lot_no" :max-height="null"
            :total="report.total" :page="report.page" :page-size="report.page_size" :loading="updating" @page="changePage" />
        </template>
      </ReportTrendPanel>
    </template>
    <template v-if="activeLine?.enabled" #monthly>
      <ProfileCuttingMonthly :line-id="activeLine.id" :today="today" :revision="monthlyRevision" />
    </template>
    <template #analysis>
      <ProfileCuttingAnalysisPanel v-if="activeLine?.enabled && report" :report="report" :line-id="activeLine.id" :busy="loading"
        @refresh-report="refreshAnalysisSource" />
    </template>
  </ProductionReportLayout>
</template>
