<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import type { ReportColumn } from '@/types/reportTable'
import type { WeldingMonthlyRow } from '@/types/welding'
import type { WeldingMonthlyReport } from '@/api/generated/types.gen'
import { computed, h } from 'vue'
import { useReportSeries } from '@/composables/useReportSeries'
import { weldingMonthsSource } from '@/api/welding'
import AppReportTable from '@/components/common/AppReportTable.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import ReportChart from '@/components/reports/AsyncReportChart'
import { formatChineseMonth } from '@/utils/dateDisplay'
import { weldingMonthlyTrendOption } from '@/utils/weldingChartOptions'
import { weldingColumnLayout, weldingDisplay } from '@/utils/weldingReport'

const props = defineProps<{ lineId: string; projectNo: string; deviceNo: string; refresh: number; active: boolean }>()
const { data: monthly, loading, error, retry } = useReportSeries<WeldingMonthlyReport>(
  () => weldingMonthsSource(props.lineId, props.projectNo, props.deviceNo), () => props.refresh, () => props.active)
const rows = computed(() => monthly.value?.rows ?? [])
const theme = useChartPalette()
const trend = computed(() => weldingMonthlyTrendOption(rows.value, theme.value))
const chartLabel = '近 12 个月焊接长度和焊接件数趋势'

const metrics = [
  ['weld_length_m', '焊接长度(m)'],
  ['welding_time', '焊接时间(h)'],
  ['involved_part_count', '焊接件数'],
  ['job_count', '作业数'],
] as const

const totals = computed(() => monthly.value?.totals)

const columns: ReportColumn<WeldingMonthlyRow>[] = [
  { key: 'c0', title: '序号', width: 56, align: 'center', fixed: 'left', render: (_row, index) => index + 1 },
  { key: 'c1', title: '生产月份', width: 120, render: row => formatChineseMonth(row.production_month) },
  ...metrics.map(([key, title], index): ReportColumn<WeldingMonthlyRow> => ({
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
  <ReportTrendPanel title="近 12 个月生产统计"
    :note="rows.length ? `${formatChineseMonth(rows[rows.length - 1].production_month)} 至 ${formatChineseMonth(rows[0].production_month)}` : ''" :chart-label="chartLabel" :summary-table-rows="5" :loading="loading && !monthly"
    :has-data="rows.length > 0" :empty="Boolean(monthly) && !rows.length" :error="error"
    loading-title="正在读取月度焊接数据" error-title="月度焊接数据读取失败" empty-title="暂无月度焊接数据" empty-message=""
    @retry="retry()">
    <template #chart>
      <ReportChart v-if="rows.length" :option="trend" :label="chartLabel" aria-hidden="true" />
    </template>
    <template #table>
      <AppReportTable v-if="totals" flex-height :columns="columns" :items="rows" :row-key="row => row.production_month" :paginate="false" :summary="rows.length > 0">
        <template #summary-c0>汇总</template>
        <template #summary-c2>{{ weldingDisplay(totals.weld_length_m, 'weld_length_m') }}</template>
        <template #summary-c3>{{ weldingDisplay(totals.working_hours, 'welding_time') }}</template>
        <template #summary-c4><span title="各月焊接件数相加，同一工件跨月可重复计入">{{ weldingDisplay(totals.involved_part_count, 'involved_part_count') }}</span></template>
        <template #summary-c5>{{ weldingDisplay(totals.job_count, 'job_count') }}</template>
      </AppReportTable>
    </template>
    <template #footer>
      <ReportDataStatus v-if="!error" status-only :meta="monthly?.meta" />
      <ReportFeedback v-if="error && rows.length" type="warning" title="月度数据更新失败" :message="error" action-label="重试" @action="retry()" />
    </template>
  </ReportTrendPanel>
</template>
