<script setup lang="ts">
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { useChartPalette } from '@/theme/reportVariables'
import type { WeldingMonthlyReport } from '@/api/generated/types.gen'
import { computed, watch } from 'vue'
import { useReportSeries } from '@/composables/useReportSeries'
import { weldingMonthsSource } from '@/api/welding'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportChart from '@/components/reports/AsyncReportChart'
import { formatChineseMonth } from '@/utils/dateDisplay'
import { weldingMonthlyTrendOption } from '@/utils/weldingChartOptions'
import { weldingDisplay } from '@/utils/weldingReport'

const props = withDefaults(defineProps<{
  lineId: string
  projectNo: string
  deviceNo: string
  refresh: number
  active: boolean
  embedded?: boolean
}>(), { embedded: false })

const emit = defineEmits<{ 'update:count': [count: number] }>()

const { data: monthly, loading, error, retry } = useReportSeries<WeldingMonthlyReport>(
  () => weldingMonthsSource(props.lineId, props.projectNo, props.deviceNo),
  () => props.refresh,
  () => props.active,
)

const rows = computed(() => monthly.value?.rows ?? [])
const totals = computed(() => monthly.value?.totals)
const theme = useChartPalette()
const trend = computed(() => weldingMonthlyTrendOption(rows.value, theme.value))

const rangeLabel = computed(() => rows.value.length
  ? `${formatChineseMonth(rows.value[rows.value.length - 1].production_month)} 至 ${formatChineseMonth(rows.value[0].production_month)}`
  : '')

watch(() => rows.value.length, count => emit('update:count', count), { immediate: true })

const monthlyColumns = [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '生产月份', ...columnWidths.month },
  { key: 'c2', title: '焊接长度 (m)', ...columnWidths.length, align: 'right' },
  { key: 'c3', title: '焊接时间 (h)', ...columnWidths.length, align: 'right' },
  { key: 'c4', title: '焊接件数 (件)', ...columnWidths.length, align: 'right' },
  { key: 'c5', title: '作业数', ...columnWidths.metric, align: 'right' },
] as const
</script>

<template>
  <component :is="embedded ? 'div' : 'section'" :class="embedded ? 'wd-monthly-embed' : 'wd-monthly-card'">
    <header v-if="!embedded" class="wd-m-hd">
      <h2>近 12 个月生产统计</h2>
      <span v-if="rangeLabel" class="wd-m-meta">{{ rangeLabel }}</span>
    </header>

    <ReportPanelState v-if="loading && !monthly" type="loading" class="min-h-40" title="正在读取月度焊接数据…" />
    <ReportPanelState v-else-if="error && !rows.length" type="error" class="min-h-40"
      title="月度焊接数据读取失败" :message="error" action-label="重试" @action="retry()" />
    <ReportPanelState v-else-if="monthly && !rows.length" class="min-h-40" title="暂无月度焊接数据" />

    <template v-else-if="rows.length">
      <div class="wd-m-chart-wrap">
        <div class="wd-m-legend">
          <div class="trend-legend">
            <span><i class="teal" />焊接长度 (m)</span>
            <span><i class="sky" />焊接件数 (件)</span>
          </div>
          <span v-if="rangeLabel" class="wd-m-meta">{{ rangeLabel }}</span>
        </div>
        <div class="wd-m-chart">
          <ReportChart :option="trend" label="近 12 个月焊接长度和焊接件数趋势" aria-hidden="true" />
        </div>
      </div>

      <AppReportTable table-id="welding-monthly" aria-label="近 12 个月焊接生产统计表"
        :columns="monthlyColumns" :items="rows" :row-key="row => row.production_month"
        :paginate="false" :max-height="null" :summary="!!totals"
      >
        <template #header-c2><i class="lr-th-dot teal" />焊接长度 (m)</template>
        <template #header-c4><i class="lr-th-dot sky" />焊接件数 (件)</template>
        <template #c0="{ index: idx }">{{ idx + 1 }}</template>
        <template #c1="{ row }"><span class="font-medium">{{ formatChineseMonth(row.production_month) }}</span></template>
        <template #c2="{ row }">{{ weldingDisplay(row.weld_length_m, 'weld_length_m', 1) }}</template>
        <template #c3="{ row }">{{ weldingDisplay(row.welding_time, 'welding_time', 1) }}</template>
        <template #c4="{ row }"><span title="按当月统计区间内的有效工件流水号去重">{{ weldingDisplay(row.involved_part_count, 'involved_part_count') }}</span></template>
        <template #c5="{ row }">{{ weldingDisplay(row.job_count, 'job_count') }}</template>
        <template #summary-c0 v-if="totals">汇总</template>
        <template #summary-c1 v-if="totals">{{ rows.length }} 个月</template>
        <template #summary-c2 v-if="totals">{{ weldingDisplay(totals.weld_length_m, 'weld_length_m', 1) }}</template>
        <template #summary-c3 v-if="totals">{{ weldingDisplay(totals.working_hours, 'welding_time', 1) }}</template>
        <template #summary-c4 v-if="totals">
          <span title="各月焊接件数相加，同一工件跨月可重复计入">{{ weldingDisplay(totals.involved_part_count, 'involved_part_count') }}</span>
        </template>
        <template #summary-c5 v-if="totals">{{ weldingDisplay(totals.job_count, 'job_count') }}</template>
      </AppReportTable>
    </template>

    <ReportFeedback
      v-if="error && rows.length"
      type="warning"
      title="月度数据更新失败"
      :message="error"
      action-label="重试"
      @action="retry()"
    />
    <ReportDataStatus v-else-if="!error && monthly" class="wd-m-status" status-only :meta="monthly.meta" />
  </component>
</template>

<style scoped>
.wd-monthly-card, .wd-monthly-embed {
  --wm-card: light-dark(#ffffff, #1c1c1f);
  --wm-tfoot: light-dark(#f9fafb, #222226);
  --wm-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --wm-hover: light-dark(rgb(15 23 42 / .028), rgb(255 255 255 / .035));
  --wm-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --wm-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --wm-fg: light-dark(#111827, #f3f3f5);
  --wm-fg-3: light-dark(#64748b, #9ca3af);
  --wm-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  font-variant-numeric: tabular-nums lining-nums;
}
.wd-monthly-card {
  background: var(--wm-card);
  border: 1px solid var(--wm-border);
  border-radius: 14px;
  overflow: hidden;
}
.wd-m-hd {
  padding: 13px 18px;
  border-bottom: 1px solid var(--wm-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.wd-m-hd h2 { margin: 0; font-size: 15px; font-weight: 650; color: var(--wm-fg); }
.wd-m-meta { font-size: 12px; color: var(--wm-fg-3); }

.wd-m-chart-wrap { padding: var(--trend-padding); border-bottom: 1px solid var(--wm-border); }
.wd-m-legend { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 4px; font-size: 12px; color: var(--wm-fg-3); }
.wd-m-chart { height: var(--trend-height); min-width: 0; }
.wd-m-chart :deep(.report-chart) { height: 100%; min-height: 208px; }

.wd-m-status:empty { display: none; }
</style>
