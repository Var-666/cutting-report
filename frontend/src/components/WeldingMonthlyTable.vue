<script setup lang="ts">
import type { DataTableBaseColumn } from 'naive-ui'
import type { WeldingMonthlyRow } from '../types/welding'
import type { WeldingMonthlyReport } from '../api/generated/types.gen'
import { computed, h, onBeforeUnmount, shallowRef, watch } from 'vue'
import { useThemeVars } from 'naive-ui'
import { reportAsyncError } from '../api/browserObservations'
import { pollReportUpdates } from '../api/reportRequests'
import { getWeldingMonths } from '../api/welding'
import AppReportTable from './AppReportTable.vue'
import ReportDataStatus from './ReportDataStatus.vue'
import ReportFeedback from './ReportFeedback.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import WeldingChart from './WeldingChart.vue'
import { formatChineseMonth } from '../utils/dateDisplay'
import { weldingMonthlyTrendOption } from '../utils/weldingChartOptions'
import { weldingColumnLayout, weldingDisplay } from '../utils/weldingReport'
import { toError } from '../utils/errors'

const props = defineProps<{ lineId: string; projectNo: string; deviceNo: string; refresh: number; active: boolean }>()
const monthly = shallowRef<WeldingMonthlyReport>()
const rows = computed(() => monthly.value?.rows ?? [])
const theme = useThemeVars()
const trend = computed(() => weldingMonthlyTrendOption(rows.value, theme.value))
const chartLabel = '近 12 个月焊接长度和焊接件数趋势'
const loading = shallowRef(false)
const error = shallowRef('')
let controller: AbortController | undefined

async function load(mode: 'read' | 'refresh' | 'poll' = 'read') {
  controller?.abort()
  const request = controller = new AbortController()
  const { lineId, projectNo, deviceNo } = props
  const get = (mode: 'read' | 'refresh' | 'poll') => getWeldingMonths(lineId, projectNo, deviceNo, request.signal, mode)
  error.value = ''
  loading.value = true
  try {
    const initial = await get(mode)
    if (request.signal.aborted) return
    monthly.value = initial
    await pollReportUpdates(initial, () => get('poll'), value => { monthly.value = value }, request.signal)
  } catch (caught) {
    if (!request.signal.aborted) error.value = toError(caught).message
  } finally {
    if (controller === request) loading.value = false
  }
}

watch([() => props.lineId, () => props.projectNo, () => props.deviceNo, () => props.refresh, () => props.active],
  ([line, project, device, refresh, active], previous) => {
    if (!active) {
      controller?.abort()
      return
    }
    if (line !== previous[0] || project !== previous[1] || device !== previous[2]) monthly.value = undefined
    load(previous[3] !== undefined && refresh !== previous[3] ? 'refresh' : monthly.value ? 'poll' : 'read').catch(reportAsyncError)
  }, { immediate: true })
onBeforeUnmount(() => controller?.abort())

const metrics = [
  ['weld_length_m', '焊接长度(m)'],
  ['welding_time', '焊接时间(h)'],
  ['involved_part_count', '焊接件数'],
  ['job_count', '作业数'],
] as const

const totals = computed(() => rows.value.reduce((sum, row) => ({
  weld_length_m: sum.weld_length_m + row.weld_length_m,
  welding_time: sum.welding_time + row.welding_time,
  involved_part_count: sum.involved_part_count + row.involved_part_count,
  job_count: sum.job_count + row.job_count,
}), { weld_length_m: 0, welding_time: 0, involved_part_count: 0, job_count: 0 }))

const columns: DataTableBaseColumn<WeldingMonthlyRow>[] = [
  { key: 'c0', title: '序号', width: 56, align: 'center', fixed: 'left', render: (_row, index) => index + 1 },
  { key: 'c1', title: '生产月份', width: 120, render: row => formatChineseMonth(row.production_month) },
  ...metrics.map(([key, title], index): DataTableBaseColumn<WeldingMonthlyRow> => ({
    key: `c${index + 2}`, title, ...weldingColumnLayout[key],
    render: row => {
      const value = weldingDisplay(row[key], key)
      if (key === 'involved_part_count') return h('span', { title: '按当月统计区间内的有效工件流水号去重' }, value)
      return value
    },
  })),
]
</script>

<template>
  <ReportTrendPanel title="月度焊接汇总" subtitle="近 12 个月" :chart-label="chartLabel" :summary-table-rows="5" :loading="loading"
    :has-data="rows.length > 0" :empty="Boolean(monthly) && !rows.length" :error="error"
    loading-title="正在读取月度焊接数据" error-title="月度焊接数据读取失败" empty-title="暂无月度焊接数据" empty-message=""
    @retry="load('refresh')">
    <template #actions>
      <ReportDataStatus v-if="monthly?.meta" :meta="monthly.meta" :busy="loading" @refresh="load('refresh')" />
    </template>
    <template #chart>
      <WeldingChart v-if="rows.length" :option="trend" :label="chartLabel" aria-hidden="true" />
    </template>
    <template #table>
      <AppReportTable flex-height :columns="columns" :items="rows" :row-key="row => row.production_month" :paginate="false" :summary="rows.length > 0">
        <template #summary-c0>汇总</template>
        <template #summary-c2>{{ weldingDisplay(totals.weld_length_m, 'weld_length_m') }}</template>
        <template #summary-c3>{{ weldingDisplay(totals.welding_time, 'welding_time') }}</template>
        <template #summary-c4><span title="各月焊接件数相加，同一工件跨月可重复计入">{{ weldingDisplay(totals.involved_part_count, 'involved_part_count') }}</span></template>
        <template #summary-c5>{{ weldingDisplay(totals.job_count, 'job_count') }}</template>
      </AppReportTable>
    </template>
    <template #footer>
      <ReportFeedback v-if="error && rows.length" type="warning" title="月度数据更新失败" :message="error" action-label="重试" @action="load('refresh')" />
    </template>
  </ReportTrendPanel>
</template>

<style scoped>
:deep(.report-trend-panel__chart) { border:0; background:transparent; }
</style>
