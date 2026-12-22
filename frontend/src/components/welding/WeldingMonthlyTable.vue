<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import type { WeldingMonthlyReport } from '@/api/generated/types.gen'
import { computed, ref, watch } from 'vue'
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
const maxLength = computed(() => Math.max(1, ...rows.value.map(r => r.weld_length_m)))

const page = ref(1)
const pageSize = 12
const pageStart = computed(() => (page.value - 1) * pageSize)
const totalPages = computed(() => Math.max(1, Math.ceil(rows.value.length / pageSize)))
const pagedRows = computed(() => rows.value.slice(pageStart.value, pageStart.value + pageSize))

const rangeLabel = computed(() => rows.value.length
  ? `${formatChineseMonth(rows.value[rows.value.length - 1].production_month)} 至 ${formatChineseMonth(rows.value[0].production_month)}`
  : '')

watch(() => rows.value.length, count => {
  emit('update:count', count)
  if (page.value > totalPages.value) page.value = 1
}, { immediate: true })

function barWidth(value: number) {
  return `${Math.max(4, Math.min(100, (value / maxLength.value) * 100)).toFixed(1)}%`
}
</script>

<template>
  <component :is="embedded ? 'div' : 'section'" :class="embedded ? 'wd-monthly-embed' : 'wd-monthly-card'">
    <header v-if="!embedded" class="wd-m-hd">
      <h2>近 12 个月生产统计</h2>
      <span v-if="rangeLabel" class="wd-m-meta">{{ rangeLabel }}</span>
    </header>

    <div v-if="loading && !monthly" class="wd-m-state" role="status">正在读取月度焊接数据…</div>
    <div v-else-if="error && !rows.length" class="wd-m-state is-error">
      <span>{{ error }}</span>
      <button type="button" class="wd-retry-btn" @click="retry()">重试</button>
    </div>
    <div v-else-if="monthly && !rows.length" class="wd-m-state">暂无月度焊接数据</div>

    <template v-else-if="rows.length">
      <div class="wd-m-chart-wrap">
        <div class="wd-m-legend">
          <div class="wd-m-leg-items">
            <span><i class="is-teal" />焊接长度 (m)</span>
            <span><i class="is-sky" />焊接件数 (件)</span>
          </div>
          <span v-if="rangeLabel" class="wd-m-meta">{{ rangeLabel }}</span>
        </div>
        <div class="wd-m-chart">
          <ReportChart :option="trend" label="近 12 个月焊接长度和焊接件数趋势" aria-hidden="true" />
        </div>
      </div>

      <div class="wd-tbl-scroll">
        <table class="lr-dt" aria-label="近 12 个月焊接生产统计表">
          <colgroup>
            <col style="width: 56px;" />
            <col style="width: 140px;" />
            <col style="width: 24%;" />
            <col style="width: 18%;" />
            <col style="width: 18%;" />
            <col style="width: 18%;" />
          </colgroup>
          <thead>
            <tr>
              <th class="idx">序号</th>
              <th>生产月份</th>
              <th class="num"><i class="lr-th-dot teal" />焊接长度 (m)</th>
              <th class="num">焊接时间 (h)</th>
              <th class="num"><i class="lr-th-dot sky" />焊接件数 (件)</th>
              <th class="num">作业数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, idx) in pagedRows" :key="row.production_month">
              <td class="idx">{{ pageStart + idx + 1 }}</td>
              <td class="primary">{{ formatChineseMonth(row.production_month) }}</td>
              <td class="num">
                <span class="lr-bar-cell">
                  <span class="lr-mini-bar teal"><i :style="{ width: barWidth(row.weld_length_m) }" /></span>
                  <span>{{ weldingDisplay(row.weld_length_m, 'weld_length_m', 1) }}</span>
                </span>
              </td>
              <td class="num">{{ weldingDisplay(row.welding_time, 'welding_time', 1) }}</td>
              <td class="num" title="按当月统计区间内的有效工件流水号去重">{{ weldingDisplay(row.involved_part_count, 'involved_part_count') }}</td>
              <td class="num">{{ weldingDisplay(row.job_count, 'job_count') }}</td>
            </tr>
          </tbody>
          <tfoot v-if="totals">
            <tr>
              <td class="idx">汇总</td>
              <td>{{ rows.length }} 个月</td>
              <td class="num">{{ weldingDisplay(totals.weld_length_m, 'weld_length_m', 1) }}</td>
              <td class="num">{{ weldingDisplay(totals.working_hours, 'welding_time', 1) }}</td>
              <td class="num" title="各月焊接件数相加，同一工件跨月可重复计入">{{ weldingDisplay(totals.involved_part_count, 'involved_part_count') }}</td>
              <td class="num">{{ weldingDisplay(totals.job_count, 'job_count') }}</td>
            </tr>
          </tfoot>
        </table>
      </div>

      <div class="lr-pager">
        <div class="lr-pg-left">
          <span>第 {{ pageStart + 1 }}–{{ Math.min(pageStart + pagedRows.length, rows.length) }} 条，共 {{ rows.length }} 条</span>
        </div>
        <div class="lr-pg-nav">
          <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="page <= 1" aria-label="上一页" @click="page--">‹</button>
          <button
            v-for="p in totalPages"
            :key="p"
            type="button"
            data-slot="lr-page"
            class="lr-pg-btn"
            :class="{ active: p === page }"
            @click="page = p"
          >
            {{ p }}
          </button>
          <button type="button" data-slot="lr-page" class="lr-pg-btn" :disabled="page >= totalPages" aria-label="下一页" @click="page++">›</button>
        </div>
      </div>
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
  --wm-fg-2: light-dark(#374151, #d4d4d8);
  --wm-fg-3: light-dark(#64748b, #9ca3af);
  --wm-teal: light-dark(#0d9488, #2dd4bf);
  --wm-sky: light-dark(#0284c7, #38bdf8);
  --wm-err: light-dark(#b91c1c, #fca5a5);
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
.wd-m-hd h2 { margin: 0; font-size: 14.5px; font-weight: 650; color: var(--wm-fg); }
.wd-m-meta { font-size: 12px; color: var(--wm-fg-3); }

.wd-m-chart-wrap { padding: 12px 18px 8px; border-bottom: 1px solid var(--wm-border); }
.wd-m-legend { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 4px; font-size: 12px; color: var(--wm-fg-3); }
.wd-m-leg-items { display: inline-flex; align-items: center; gap: 14px; }
.wd-m-leg-items span { display: inline-flex; align-items: center; gap: 6px; }
.wd-m-leg-items i { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.wd-m-leg-items i.is-teal { background: var(--wm-teal); }
.wd-m-leg-items i.is-sky { background: var(--wm-sky); }
.wd-m-chart { height: 224px; min-width: 0; }
.wd-m-chart :deep(.report-chart) { height: 100%; min-height: 208px; }

.wd-m-state {
  min-height: 160px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 13px;
  color: var(--wm-fg-3);
  padding: 24px;
}
.wd-m-state.is-error { color: var(--wm-err); }
.wd-retry-btn {
  appearance: none;
  border: 1px solid var(--wm-border-strong);
  background: var(--wm-card);
  color: var(--wm-fg-2);
  font: inherit;
  font-size: 12px;
  height: 28px;
  padding: 0 10px;
  border-radius: 7px;
  cursor: pointer;
}

.wd-tbl-scroll { overflow-x: auto; scrollbar-width: thin; scrollbar-color: transparent transparent; }
.wd-monthly-embed:hover .wd-tbl-scroll, .wd-monthly-card:hover .wd-tbl-scroll { scrollbar-color: var(--wm-scroll) transparent; }
.wd-tbl-scroll::-webkit-scrollbar { width: 6px; height: 6px; }
.wd-tbl-scroll::-webkit-scrollbar-thumb { background: transparent; border-radius: 99px; }
.wd-monthly-embed:hover .wd-tbl-scroll::-webkit-scrollbar-thumb, .wd-monthly-card:hover .wd-tbl-scroll::-webkit-scrollbar-thumb { background: var(--wm-scroll); }

.lr-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.lr-dt thead th {
  padding: 10px 14px;
  border-bottom: 1px solid var(--wm-border);
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--wm-fg-2);
  white-space: nowrap;
  background: var(--wm-tfoot);
}
.lr-dt th.num, .lr-dt td.num { text-align: right; }
.lr-dt th.idx, .lr-dt td.idx { text-align: center; padding-left: 10px; padding-right: 10px; color: var(--wm-fg-3); }
.lr-dt tbody td {
  height: 43px;
  padding: 0 14px;
  border-bottom: 1px solid var(--wm-border);
  color: var(--wm-fg-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.lr-dt tbody tr:last-child td { border-bottom: 0; }
.lr-dt tbody tr:hover td { background: var(--wm-hover); }
.lr-dt td.primary { color: var(--wm-fg); font-weight: 600; }
.lr-dt tfoot td {
  height: 40px;
  padding: 0 14px;
  border-top: 1px solid var(--wm-border-strong);
  background: var(--wm-tfoot);
  font-size: 13px;
  font-weight: 650;
  color: var(--wm-fg);
}
.lr-th-dot { display: inline-block; width: 6px; height: 6px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
.lr-th-dot.teal { background: var(--wm-teal); }
.lr-th-dot.sky { background: var(--wm-sky); }
.lr-bar-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.lr-bar-cell > span:last-child { min-width: 58px; text-align: right; color: var(--wm-fg); font-weight: 600; }
.lr-mini-bar { width: 42px; height: 4.5px; border-radius: 99px; background: var(--wm-slot); overflow: hidden; flex-shrink: 0; }
.lr-mini-bar i { display: block; height: 100%; border-radius: 99px; }
.lr-mini-bar.teal i { background: var(--wm-teal); }

.lr-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 18px;
  border-top: 1px solid var(--wm-border);
  font-size: 12px;
  color: var(--wm-fg-3);
}
.lr-pg-left { display: flex; align-items: center; gap: 8px; white-space: nowrap; }
.lr-pg-nav { display: flex; align-items: center; gap: 3px; }
.lr-pg-btn {
  appearance: none;
  border: 1px solid transparent;
  background: transparent;
  color: var(--wm-fg-2);
  font: inherit;
  font-size: 12px;
  min-width: 26px;
  height: 26px;
  padding: 0 6px;
  border-radius: 6px;
  cursor: pointer;
}
.lr-pg-btn:hover:not(:disabled) { background: var(--wm-hover); color: var(--wm-fg); }
.lr-pg-btn.active { background: var(--wm-slot); border-color: var(--wm-border); color: var(--wm-fg); font-weight: 600; }
.lr-pg-btn:disabled { opacity: .35; cursor: not-allowed; }
.wd-m-status:empty { display: none; }
</style>
