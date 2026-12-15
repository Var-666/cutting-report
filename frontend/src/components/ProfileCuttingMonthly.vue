<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import type { DataTableBaseColumn } from 'naive-ui'
import { useThemeVars } from 'naive-ui'
import { getProfileCuttingMonthly } from '../api/profileCutting.ts'
import type { ProfileCuttingBucket, ProfileCuttingMonthlyReport } from '../api/generated/types.gen'
import { pollReportUpdates, type ReportReadMode } from '../api/reportRequests.ts'
import { formatChineseMonth } from '../utils/dateDisplay.ts'
import { coverageLabel, machineTime, profileCuttingChartOption } from '../utils/profileCuttingChart.ts'
import { toError } from '../utils/errors.ts'
import AppReportTable from './AppReportTable.vue'
import ReportDataStatus from './ReportDataStatus.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import ReportChart from './WeldingChart.vue'

const props = defineProps<{ lineId: string; today: string; revision: number }>()
const monthly = shallowRef<ProfileCuttingMonthlyReport | null>(null)
const loading = shallowRef(false)
const preparing = shallowRef(false)
const error = shallowRef('')
const refresh = shallowRef(0)
const theme = useThemeVars()
const rows = computed(() => monthly.value?.rows ?? [])
const option = computed(() => profileCuttingChartOption([...rows.value].reverse(), 'cut_length_m', 'month', theme.value))
const updating = computed(() => loading.value || Boolean(monthly.value?.meta.report_data.refreshing && !error.value))

watch([() => props.lineId, () => props.today, () => props.revision, refresh],
  async ([lineId, today, revision, retry], previous, onCleanup) => {
    if (lineId !== previous[0] || today !== previous[1]) monthly.value = null
    const sameScope = lineId === previous[0] && today === previous[1]
    const mode: ReportReadMode = sameScope && (revision !== previous[2] || retry !== previous[3]) ? 'refresh' : 'read'
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    const signal = controller.signal
    loading.value = true
    preparing.value = false
    error.value = ''
    try {
      const result = await getProfileCuttingMonthly(lineId, today, {
        signal, mode, onPreparing: () => { if (!signal.aborted) preparing.value = true },
      })
      if (signal.aborted) return
      monthly.value = result
      loading.value = false
      preparing.value = false
      await pollReportUpdates(result, () => getProfileCuttingMonthly(lineId, today, { signal, mode: 'poll' }),
        value => { monthly.value = value }, signal)
    } catch (cause) {
      if (!signal.aborted) error.value = toError(cause).message
    } finally {
      if (!signal.aborted) loading.value = false
    }
  }, { immediate: true })

const columns: DataTableBaseColumn<ProfileCuttingBucket>[] = [
  { key: 'c0', title: '生产月份', render: row => formatChineseMonth(row.period) },
  { key: 'c6', title: '完工零件（件）', align: 'right', render: row => row.activity.completed_parts },
  { key: 'c7', title: '零件切割（米）', align: 'right', render: row => row.activity.part_length_m?.toFixed(3) ?? '—' },
  { key: 'c8', title: '运行时长', align: 'right', render: row => row.activity.utilization === null ? '—' : machineTime(row.activity.running) },
  { key: 'c9', title: '采集时段稼动率', align: 'right', render: row => row.activity.utilization === null ? '—' : `${row.activity.utilization}%` },
  { key: 'c10', title: '日历覆盖率', align: 'right', render: row => coverageLabel(row.activity.coverage) },
  { key: 'c11', title: '其中返工完成（件）', align: 'right', render: row => row.activity.recovered_parts },
  { key: 'c12', title: '缺标识（条）', align: 'right', render: row => row.activity.unidentified_samples },
  { key: 'c1', title: '完工原料（份）', align: 'right', render: row => row.lot_count },
  { key: 'c2', title: '套料零件（件）', align: 'right', render: row => row.part_count ?? '—' },
  { key: 'c3', title: '整料切割（米）', align: 'right', render: row => row.cut_length_m?.toFixed(3) ?? '—' },
  { key: 'c4', title: '开孔数（个）', align: 'right', render: row => row.hole_count ?? '—' },
  { key: 'c5', title: '待核对（份）', align: 'right', render: row => row.review_count },
]
</script>

<template>
  <ReportTrendPanel title="近 12 个月生产统计"
    :note="monthly ? `${formatChineseMonth(monthly.start)} 至 ${formatChineseMonth(monthly.end)}` : ''" chart-label="月度整料切割长度趋势"
    :summary-table-rows="5" :has-data="rows.length > 0" :loading="updating" :error="error"
    :loading-title="preparing ? '后台正在准备月度汇总' : '正在读取月度汇总'"
    error-title="月度汇总读取失败" empty-message="" @retry="refresh += 1">
    <template #chart>
      <ReportChart v-if="rows.length" :option="option" label="月度整料切割长度趋势" aria-hidden="true" />
    </template>
    <template #table>
      <AppReportTable flex-height :items="rows" :columns="columns" :row-key="row => row.period" :paginate="false" :summary="Boolean(monthly)">
        <template #summary-c0>汇总</template>
        <template #summary-c6>{{ monthly?.summary.activity.completed_parts }}</template>
        <template #summary-c7>{{ monthly?.summary.activity.part_length_m?.toFixed(3) ?? '—' }}</template>
        <template #summary-c8>{{ monthly && monthly.summary.activity.utilization !== null ? machineTime(monthly.summary.activity.running) : '—' }}</template>
        <template #summary-c9>{{ monthly && monthly.summary.activity.utilization !== null ? monthly.summary.activity.utilization + '%' : '—' }}</template>
        <template #summary-c10>{{ monthly ? coverageLabel(monthly.summary.activity.coverage) : '—' }}</template>
        <template #summary-c11>{{ monthly?.summary.activity.recovered_parts }}</template>
        <template #summary-c12>{{ monthly?.summary.activity.unidentified_samples }}</template>
        <template #summary-c1>{{ monthly?.summary.lot_count }}</template>
        <template #summary-c2>{{ monthly?.summary.part_count ?? '—' }}</template>
        <template #summary-c3>{{ monthly?.summary.cut_length_m?.toFixed(3) ?? '—' }}</template>
        <template #summary-c4>{{ monthly?.summary.hole_count ?? '—' }}</template>
        <template #summary-c5>{{ monthly?.summary.review_count }}</template>
      </AppReportTable>
    </template>
    <template #footer>
      <ReportDataStatus v-if="!error" status-only :meta="monthly?.meta" />
      <p v-if="error && rows.length" class="monthly-error" role="alert">{{ error }}</p>
    </template>
  </ReportTrendPanel>
</template>

<style scoped>
.report-trend-panel{margin:0}
.monthly-error{margin:0;padding:var(--space-2) var(--space-4);color:rgb(var(--warning-color))}
</style>
