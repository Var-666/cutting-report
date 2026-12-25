<script setup lang="ts">
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { useChartPalette } from '@/theme/reportVariables'
import { computed, watch } from 'vue'
import { profileMonthsSource } from '@/api/profileCutting.ts'
import type { ProfileCuttingMonthlyReport } from '@/api/generated/types.gen'
import { useReportSeries } from '@/composables/useReportSeries'
import { formatChineseMonth } from '@/utils/dateDisplay.ts'
import { coverageLabel, machineTime, profileMonthlyOption } from '@/utils/profileCuttingChart.ts'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportChart from '@/components/reports/AsyncReportChart'

const props = withDefaults(defineProps<{
  lineId: string
  today: string
  revision: number
  active: boolean
  embedded?: boolean
}>(), { embedded: false })

const emit = defineEmits<{ 'update:count': [count: number] }>()

const { data: monthly, loading, error, retry } = useReportSeries<ProfileCuttingMonthlyReport>(
  () => profileMonthsSource(props.lineId, props.today), () => props.revision, () => props.active)

const theme = useChartPalette()
const rows = computed(() => monthly.value?.rows ?? [])
const option = computed(() => profileMonthlyOption(rows.value, theme.value))

const rangeLabel = computed(() => monthly.value
  ? `${formatChineseMonth(monthly.value.start)} 至 ${formatChineseMonth(monthly.value.end)}`
  : '')

const num1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const num0 = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })

watch(() => rows.value.length, count => emit('update:count', count), { immediate: true })

function fmtLen(val: number | null | undefined) {
  return val == null ? '—' : num1.format(val)
}

function fmtUtil(val: number | null | undefined) {
  return val == null ? '—' : `${val.toFixed(1)}%`
}

const monthlyColumns = [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '生产月份', ...columnWidths.month },
  { key: 'c2', title: '完工零件 (件)', ...columnWidths.length, align: 'right' },
  { key: 'c3', title: '零件切割 (m)', ...columnWidths.length, align: 'right' },
  { key: 'c4', title: '整料切割 (m)', ...columnWidths.length, align: 'right' },
  { key: 'c5', title: '运行时长', ...columnWidths.metric, align: 'right' },
  { key: 'c6', title: '稼动率', ...columnWidths.metric, align: 'right' },
  { key: 'c7', title: '覆盖率', ...columnWidths.metric, align: 'right' },
] as const
</script>

<template>
  <component :is="embedded ? 'div' : 'section'" :class="embedded ? 'pc-m-embed' : 'pc-m-card'">
    <header v-if="!embedded" class="pc-m-hd">
      <h2>近 12 个月生产统计</h2>
      <span v-if="rangeLabel" class="pc-m-meta">{{ rangeLabel }}</span>
    </header>

    <ReportPanelState v-if="loading && !monthly" type="loading" class="min-h-40" title="正在读取月度汇总…" />
    <ReportPanelState v-else-if="error && !rows.length" type="error" class="min-h-40"
      title="月度汇总读取失败" :message="error" action-label="重试" @action="retry()" />
    <ReportPanelState v-else-if="monthly && !rows.length" class="min-h-40" title="暂无月度统计数据" />

    <template v-else-if="rows.length">
      <div class="pc-m-chart-wrap">
        <div class="pc-m-chart-hd">
          <span v-if="rangeLabel" class="pc-m-meta">{{ rangeLabel }}</span>
          <div class="trend-legend" aria-hidden="true">
            <span><i class="teal" />整料切割 (m)</span>
            <span><i class="sky" />完工零件 (件)</span>
          </div>
        </div>
        <div class="pc-m-chart">
          <ReportChart :option="option" label="月度整料切割长度与完工零件趋势" aria-hidden="true" />
        </div>
      </div>

      <AppReportTable table-id="profile-monthly" aria-label="近 12 个月型材切割生产统计表"
        :columns="monthlyColumns" :items="rows" :row-key="row => row.period"
        :paginate="false" :max-height="null" :summary="!!monthly"
      >
        <template #header-c2><i class="lr-th-dot sky" />完工零件 (件)</template>
        <template #header-c3><i class="lr-th-dot teal" />零件切割 (m)</template>
        <template #c0="{ index: idx }">{{ idx + 1 }}</template>
        <template #c1="{ row }"><span class="font-medium">{{ formatChineseMonth(row.period) }}</span></template>
        <template #c2="{ row }">{{ num0.format(row.activity.completed_parts) }}</template>
        <template #c3="{ row }">{{ fmtLen(row.activity.part_length_m) }}</template>
        <template #c4="{ row }">{{ fmtLen(row.cut_length_m) }}</template>
        <template #c5="{ row }">{{ row.activity.utilization === null ? '—' : machineTime(row.activity.running) }}</template>
        <template #c6="{ row }">{{ fmtUtil(row.activity.utilization) }}</template>
        <template #c7="{ row }">{{ coverageLabel(row.activity.coverage) }}</template>
        <template #summary-c0 v-if="monthly">汇总</template>
        <template #summary-c1 v-if="monthly">{{ rows.length }} 个月</template>
        <template #summary-c2 v-if="monthly">{{ num0.format(monthly.summary.activity.completed_parts) }}</template>
        <template #summary-c3 v-if="monthly">{{ fmtLen(monthly.summary.activity.part_length_m) }}</template>
        <template #summary-c4 v-if="monthly">{{ fmtLen(monthly.summary.cut_length_m) }}</template>
        <template #summary-c5 v-if="monthly">{{ monthly.summary.activity.utilization === null ? '—' : machineTime(monthly.summary.activity.running) }}</template>
        <template #summary-c6 v-if="monthly">{{ fmtUtil(monthly.summary.activity.utilization) }}</template>
        <template #summary-c7 v-if="monthly">{{ coverageLabel(monthly.summary.activity.coverage) }}</template>
      </AppReportTable>
    </template>

    <FeedbackAlert v-if="monthly?.summary.activity.missing_length_count" severity="warning" class="py-2">
      零件切割长度按已有采集数据汇总，另有 {{ monthly.summary.activity.missing_length_count }} 条记录缺少长度。
    </FeedbackAlert>
    <FeedbackAlert v-if="error && rows.length" severity="error">{{ error }}</FeedbackAlert>
    <ReportDataStatus v-else-if="!error && monthly" class="pc-m-status" status-only :meta="monthly.meta" />
  </component>
</template>

<style scoped>
.pc-m-card, .pc-m-embed {
  --pm-card: light-dark(#ffffff, #1c1c1f);
  --pm-tfoot: light-dark(#f9fafb, #222226);
  --pm-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --pm-hover: light-dark(rgb(15 23 42 / .028), rgb(255 255 255 / .035));
  --pm-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --pm-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --pm-fg: light-dark(#111827, #f3f3f5);
  --pm-fg-3: light-dark(#64748b, #9ca3af);
  --pm-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  font-variant-numeric: tabular-nums lining-nums;
}
.pc-m-card { background: var(--pm-card); border: 1px solid var(--pm-border); border-radius: 14px; overflow: hidden; }
.pc-m-hd { padding: 13px 18px; border-bottom: 1px solid var(--pm-border); display: flex; align-items: center; justify-content: space-between; }
.pc-m-hd h2 { margin: 0; font-size: 15px; font-weight: 650; color: var(--pm-fg); }
.pc-m-meta { font-size: 12px; color: var(--pm-fg-3); }

.pc-m-chart-wrap { padding: var(--trend-padding); border-bottom: 1px solid var(--pm-border); }
.pc-m-chart-hd { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 4px; }
.pc-m-chart { height: var(--trend-height); min-width: 0; }
.pc-m-chart :deep(.report-chart) { height: 100%; min-height: 204px; }

.pc-m-status:empty { display: none; }
</style>
