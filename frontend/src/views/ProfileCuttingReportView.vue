<script setup lang="ts">
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import StatusBadge from '@/components/common/StatusBadge.vue'
import { useReportLifecycle } from '../composables/useReportLifecycle'
import { computed, h, reactive, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { ReportColumn } from '@/types/reportTable'
import type { ProfileTask, ProfileCuttingReport } from '../api/generated/types.gen'
import { profileReportSource } from '../api/profileCutting.ts'
import { reportToday } from '../api/reportDates.ts'
import { useReportSeries } from '../composables/useReportSeries'
import AppReportTable from '@/components/common/AppReportTable.vue'
import ProductionReportLayout from '@/components/reports/ProductionReportLayout.vue'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'
import ProfileCuttingAnalysisPanel from '@/components/profile-cutting/ProfileCuttingAnalysisPanel.vue'
import ProfileMachineTimeline from '@/components/profile-cutting/ProfileMachineTimeline.vue'
import { machineTime } from '../utils/profileCuttingChart.ts'
import ProfileCuttingMonthly from '@/components/profile-cutting/ProfileCuttingMonthly.vue'
import ProfileCuttingTrend from '@/components/profile-cutting/ProfileCuttingTrend.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import { useDeviceSwitchQuery } from '../composables/useDeviceSwitchQuery.ts'
import { deviceSelection } from '../state/devices.ts'
import { session } from '../state/session'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { mergeOwnedQuery, profileReportQuery, sameRouteQuery } from '../utils/reportRouteState.ts'

const route = useRoute()
const router = useRouter()
const reportPath = route.path
const activeLine = computed(() => deviceSelection.items.find(
  line => line.id === deviceSelection.id && line.type === 'profile_cutting',
))
const pageActive = shallowRef(true)
const today = shallowRef(reportToday())
useReportLifecycle(pageActive, () => { today.value = reportToday() })
const initial = profileReportQuery(route.query, today.value)
const statusLabels = { active: '加工中', completed: '已完成', exception: '异常' }
type TaskFilter = ProfileCuttingReport['task_status']
const draft = reactive({ start: initial.start, end: initial.end })
const filters = shallowRef(initial)
const monthlyRevision = shallowRef(0)
const report = shallowRef<ProfileCuttingReport | null>(null)
const appliedPeriod = computed(() => {
  const value = report.value
  return !value ? '' : value.start === value.end ? value.start : `${value.start} 至 ${value.end}`
})
const datesChanged = computed(() => draft.start !== report.value?.start || draft.end !== report.value.end)
let writtenQueryPath = ''

useDeviceSwitchQuery('profile-cutting-report', () => ({
  start: report.value?.start, end: report.value?.end, page: undefined, task_status: undefined,
}))

watch([() => route.fullPath, pageActive], ([path, active]) => {
  const internal = path === writtenQueryPath
  writtenQueryPath = ''
  if (!active || internal || route.path !== reportPath) return
  const { start, end, page, task_status } = profileReportQuery(route.query, today.value)
  if (start === filters.value.start && end === filters.value.end && page === filters.value.page && task_status === filters.value.task_status) return
  Object.assign(draft, { start, end })
  filters.value = { start, end, page, task_status }
})

const { data, loading: fetching, error, refetch } = useReportSeries<ProfileCuttingReport>(
  () => profileReportSource(activeLine.value?.id ?? '', filters.value),
  () => monthlyRevision.value, () => pageActive.value && !!activeLine.value?.enabled,
)
const manual = shallowRef(false)
const loading = computed(() => fetching.value && (manual.value || !data.value))
watch(() => activeLine.value?.id, () => { report.value = null })
watch([data, fetching], async ([result, pending]) => {
  if (!pending) manual.value = false
  if (!pageActive.value || !activeLine.value?.enabled || !result || error.value) return
  if (pending) { report.value ??= result; return }
  const lastPage = Math.max(1, Math.ceil(result.task_total / result.page_size))
  if (filters.value.page > lastPage) {
    filters.value = { ...filters.value, page: lastPage }
    return
  }
  report.value = result
  const appliedQuery = mergeOwnedQuery(route.query, ['start', 'end', 'page', 'task_status'], {
    start: result.start, end: result.end, task_status: result.task_status ?? undefined, page: result.page > 1 ? result.page : undefined,
  })
  if (route.path === reportPath && !sameRouteQuery(route.query, appliedQuery)) {
    writtenQueryPath = router.resolve({ query: appliedQuery }).fullPath
    await router.replace({ query: appliedQuery })
  }
}, { immediate: true })

function submit() {
  if (draft.start === filters.value.start && draft.end === filters.value.end) reload()
  else filters.value = { ...draft, task_status: null, page: 1 }
}

function changePage(page: number, status = report.value?.task_status ?? null) {
  if (loading.value || !report.value) return
  filters.value = { start: report.value.start, end: report.value.end, page, task_status: status }
}

function reload() {
  manual.value = true
  monthlyRevision.value += 1
}

function refreshAnalysisSource() {
  const value = report.value
  if (loading.value || !value || filters.value.start !== value.start || filters.value.end !== value.end) return
  return refetch()
}

const metrics = computed(() => {
  if (!report.value) return []
  const { lot_count, hole_count, activity } = report.value.summary
  const observed = activity.utilization !== null
  const sampled = Boolean(report.value.last_sample || observed || lot_count || activity.completed_parts)
  return [
    { title: '完工零件', value: sampled ? activity.completed_parts : null, unit: '件', icon: 'grid', color: 'rgb(var(--info-color))', trendLabel: activity.recovered_parts ? `其中返工完成 ${activity.recovered_parts} 件` : '按套料号和零件号去重' },
    { title: '完工原料', value: sampled ? lot_count : null, unit: '份', icon: 'tasks', color: 'rgb(var(--success-color))', trendLabel: `期末在制 ${report.value.active_count} 份` },
    { title: '零件切割长度', value: sampled ? activity.part_length_m : null, unit: '米', precision: 3, icon: 'ruler', color: 'rgb(var(--length-color))', trendLabel: sampled ? `完工原料开孔 ${hole_count ?? '—'} 个` : '无采集记录' },
    { title: '运行时长', value: observed ? machineTime(activity.running) : null, icon: 'clock', color: 'rgb(var(--duration-color))', trendLabel: observed ? `待机 ${machineTime(activity.idle)}` : '无有效采集区间' },
  ]
})

const columns: ReportColumn<ProfileTask>[] = [
  { key: 'ship_name', title: '船名', render: row => row.ship_name ?? '—' },
  { key: 'ship_no', className: 'code-column', title: '船号', render: row => row.ship_no ?? '—' },
  { key: 'section_no', className: 'code-column', title: '分段号', render: row => row.section_no ?? '—' },
  { key: 'task_names', title: '任务名称', render: row => row.task_names.join('、') || '—' },
  { key: 'lot_no', className: 'code-column', title: '套料号', render: row => row.lot_no },
  { key: 'status', title: '状态', render: row => row.status === 'exception'
    ? h(StatusBadge, { severity: 'warning' }, () => row.needs_review ? '待核对' : '异常')
    : row.carried ? '结转在制' : statusLabels[row.status] },
  { key: 'period_parts', title: '本期完工', align: 'right', render: row => row.period_parts },
  { key: 'part_count', title: '总件数', align: 'right', render: row => row.part_count ?? '—' },
  { key: 'completed_parts', title: '累计完工', align: 'right', render: row => row.completed_parts ?? '—' },
  { key: 'remaining', title: '剩余件数', align: 'right', render: row => row.remaining_parts ?? '—' },
  { key: 'progress', title: '完成率', align: 'right', render: row =>
    row.completion_percent == null ? '—' : `${row.completion_percent.toFixed(1)}%` },
  { key: 'last_seen', title: '最近任务记录', render: row => formatChineseDateTime(row.last_seen) },
  { key: 'started_at', title: '开始时间（北京时间）', render: row => formatChineseDateTime(row.started_at, '—') },
  { key: 'completed_at', title: '结束时间（北京时间）', render: row => formatChineseDateTime(row.completed_at, '—') },
  { key: 'cut_length_m', title: '整料切割（米）', align: 'right', render: row => row.cut_length_m?.toFixed(3) ?? '—' },
  { key: 'hole_count', title: '开孔数（个）', align: 'right', render: row => row.hole_count ?? '—' },
]
</script>

<template>
  <ProductionReportLayout>
    <template #header>
      <StandardReportQuery v-if="activeLine?.enabled" v-model:start-date="draft.start" v-model:end-date="draft.end"
        class="report-hero-query" aria-label="型材切割查询条件" :anchor-date="today" :loading="loading"
        :show-loading="!report" :has-data="Boolean(report)" :date-dirty="datesChanged" :applied-range="appliedPeriod" period-only @submit="submit" />
    </template>
    <template #feedback>
      <ReportPanelState v-if="!activeLine?.enabled" title="型材切割数据源未连接" :message="session.user?.role === 'admin' ? '接入数据源后，这里会自动显示生产数据。' : '请联系管理员接入数据源后再查看。'"
        :action-label="session.user?.role === 'admin' ? '数据库配置' : undefined" @action="router.push({ name: 'database' })" />
      <template v-else>
        <ReportPanelState v-if="error" type="error" title="读取型材切割报表失败" :message="error"
          action-label="重试" @action="reload" />
        <ReportPanelState v-else-if="loading && !report" type="loading"
          title="正在读取型材切割报表…" />

        <ReportDataStatus v-if="!error" status-only :meta="report?.meta" />
      </template>
    </template>
    <template v-if="activeLine?.enabled && report" #metrics>
      <section class="report-kpi-grid" aria-label="型材切割汇总">
        <HomeKpiCard v-for="metric in metrics" :key="metric.title" v-bind="metric" variant="report" />
      </section>
      <FeedbackAlert v-if="report.summary.activity.unidentified_samples" severity="warning">
        {{ report.summary.activity.unidentified_samples }} 条零件状态记录缺少套料号或零件号，未计入件数和切割长度。请核对采集标识。
      </FeedbackAlert>
      <FeedbackAlert v-if="report.summary.review_count" severity="warning">
        {{ report.summary.review_count }} 份原料有待核对指标，对应数值暂缓计入汇总。
      </FeedbackAlert>
    </template>
    <template v-if="activeLine?.enabled && report" #trends>
      <div class="report-chart-pair">
        <ProfileCuttingTrend kind="production" :rows="report.trend" :hourly="report.granularity === 'hour'" :busy="loading && manual" />
        <ProfileCuttingTrend kind="processing" :rows="report.trend" :hourly="report.granularity === 'hour'" :busy="loading && manual" />
      </div>
    </template>
    <template v-if="activeLine?.enabled && report" #details>
      <ProfileMachineTimeline :report="report" />
      <ReportTrendPanel title="套料生产明细" :subtitle="appliedPeriod" :show-chart="false" fit-table-content
        :height="report.tasks.length ? 0 : 128" :has-data="report.tasks.length > 0"
        :empty="!report.tasks.length" :empty-title="report.task_status ? '没有符合筛选条件的任务' : '所选日期内暂无套料任务'" retry-label="">
        <template #actions>
          <Tabs aria-label="任务状态" :model-value="report.task_status ?? 'all'"
            @update:model-value="value => changePage(1, value === 'all' ? null : value as TaskFilter)" :inert="loading"><TabsList>
            <TabsTrigger value="all">全部</TabsTrigger>
            <TabsTrigger v-for="(label, key) in statusLabels" :key="key" :value="key">{{ label }}{{ key === 'exception' && report.exception_count ? ' ' + report.exception_count : '' }}</TabsTrigger>
          </TabsList></Tabs>
        </template>
        <template #table>
          <AppReportTable :items="report.tasks" :columns="columns" :row-key="row => row.lot_no" :max-height="null"
            :total="report.task_total" :page="report.page" :page-size="report.page_size" :loading="loading" @page="changePage" />
        </template>
      </ReportTrendPanel>
    </template>
    <template v-if="activeLine?.enabled" #monthly>
      <ProfileCuttingMonthly :active="pageActive" :line-id="activeLine.id" :today="today" :revision="monthlyRevision" />
    </template>
    <template #analysis>
      <ProfileCuttingAnalysisPanel :active="pageActive" v-if="activeLine?.enabled && report" :report="report" :line-id="activeLine.id" :busy="loading"
        @refresh-report="refreshAnalysisSource" />
    </template>
  </ProductionReportLayout>
</template>
