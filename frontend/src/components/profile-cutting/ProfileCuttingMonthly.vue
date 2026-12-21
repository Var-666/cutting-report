<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import { computed } from 'vue'
import type { ReportColumn } from '@/types/reportTable'
import { profileMonthsSource } from '@/api/profileCutting.ts'
import type { ProfileCuttingBucket, ProfileCuttingMonthlyReport } from '@/api/generated/types.gen'
import { useReportSeries } from '@/composables/useReportSeries'
import { formatChineseMonth } from '@/utils/dateDisplay.ts'
import { coverageLabel, machineTime, profileCuttingChartOption } from '@/utils/profileCuttingChart.ts'
import AppReportTable from '@/components/common/AppReportTable.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import ReportChart from '@/components/reports/AsyncReportChart'

const props = defineProps<{ lineId: string; today: string; revision: number; active: boolean }>()
const { data: monthly, loading, error, retry } = useReportSeries<ProfileCuttingMonthlyReport>(
  () => profileMonthsSource(props.lineId, props.today), () => props.revision, () => props.active)
const theme = useChartPalette()
const rows = computed(() => monthly.value?.rows ?? [])
const option = computed(() => profileCuttingChartOption([...rows.value].reverse(), 'cut_length_m', 'month', theme.value))

const columns: ReportColumn<ProfileCuttingBucket>[] = [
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
    :summary-table-rows="5" :has-data="rows.length > 0" :loading="loading && !monthly" :error="error"
    loading-title="正在读取月度汇总"
    error-title="月度汇总读取失败" empty-message="" @retry="retry()">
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
      <p v-if="monthly?.summary.activity.missing_length_count" class="monthly-note">
        零件切割长度按已有采集数据汇总，另有 {{ monthly.summary.activity.missing_length_count }} 条记录缺少长度。补齐源数据后可刷新核对。
      </p>
      <ReportDataStatus v-if="!error" status-only :meta="monthly?.meta" />
      <p v-if="error && rows.length" class="monthly-error" role="alert">{{ error }}</p>
    </template>
  </ReportTrendPanel>
</template>

<style scoped>
.report-trend-panel{margin:0}
.monthly-error{margin:0;padding:var(--space-2) var(--space-4);color:rgb(var(--warning-color))}
.monthly-note{margin:0;padding:var(--space-2) var(--space-4);color:var(--muted-foreground);line-height:1.6;font-size:var(--font-auxiliary)}
</style>
