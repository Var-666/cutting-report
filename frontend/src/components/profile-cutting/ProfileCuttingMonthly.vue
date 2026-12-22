<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import { computed, ref, watch } from 'vue'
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
const maxPartLen = computed(() => Math.max(1, ...rows.value.map(r => r.activity.part_length_m ?? 0)))

const page = ref(1)
const pageSize = 12
const pageStart = computed(() => (page.value - 1) * pageSize)
const totalPages = computed(() => Math.max(1, Math.ceil(rows.value.length / pageSize)))
const pagedRows = computed(() => rows.value.slice(pageStart.value, pageStart.value + pageSize))

const rangeLabel = computed(() => monthly.value
  ? `${formatChineseMonth(monthly.value.start)} 至 ${formatChineseMonth(monthly.value.end)}`
  : '')

const num1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const num0 = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })

watch(() => rows.value.length, count => {
  emit('update:count', count)
  if (page.value > totalPages.value) page.value = 1
}, { immediate: true })

function fmtLen(val: number | null | undefined) {
  return val == null ? '—' : num1.format(val)
}

function fmtUtil(val: number | null | undefined) {
  return val == null ? '—' : `${val.toFixed(1)}%`
}

function barWidth(value: number | null) {
  if (value == null || value <= 0) return '0%'
  return `${Math.max(4, Math.min(100, (value / maxPartLen.value) * 100)).toFixed(1)}%`
}
</script>

<template>
  <component :is="embedded ? 'div' : 'section'" :class="embedded ? 'pc-m-embed' : 'pc-m-card'">
    <header v-if="!embedded" class="pc-m-hd">
      <h2>近 12 个月生产统计</h2>
      <span v-if="rangeLabel" class="pc-m-meta">{{ rangeLabel }}</span>
    </header>

    <div v-if="loading && !monthly" class="pc-m-state" role="status">正在读取月度汇总…</div>
    <div v-else-if="error && !rows.length" class="pc-m-state is-error">
      <span>{{ error }}</span>
      <button type="button" class="pc-retry-btn" @click="retry()">重试</button>
    </div>
    <div v-else-if="monthly && !rows.length" class="pc-m-state">暂无月度统计数据</div>

    <template v-else-if="rows.length">
      <div class="pc-m-chart-wrap">
        <div class="pc-m-chart-hd">
          <span v-if="rangeLabel" class="pc-m-meta">{{ rangeLabel }}</span>
          <div class="pc-m-legend" aria-hidden="true">
            <span><i class="is-teal" />整料切割 (m)</span>
            <span><i class="is-sky" />完工零件 (件)</span>
          </div>
        </div>
        <div class="pc-m-chart">
          <ReportChart :option="option" label="月度整料切割长度与完工零件趋势" aria-hidden="true" />
        </div>
      </div>

      <div class="pc-tbl-scroll">
        <table class="lr-dt" aria-label="近 12 个月型材切割生产统计表">
          <colgroup>
            <col style="width: 56px;" />
            <col style="width: 132px;" />
            <col style="width: 14%;" />
            <col style="width: 18%;" />
            <col style="width: 15%;" />
            <col style="width: 14%;" />
            <col style="width: 12%;" />
            <col style="width: 12%;" />
          </colgroup>
          <thead>
            <tr>
              <th class="idx">序号</th>
              <th>生产月份</th>
              <th class="num"><i class="lr-th-dot sky" />完工零件 (件)</th>
              <th class="num"><i class="lr-th-dot teal" />零件切割 (m)</th>
              <th class="num">整料切割 (m)</th>
              <th class="num">运行时长</th>
              <th class="num">稼动率</th>
              <th class="num">覆盖率</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, idx) in pagedRows" :key="row.period">
              <td class="idx">{{ pageStart + idx + 1 }}</td>
              <td class="primary">{{ formatChineseMonth(row.period) }}</td>
              <td class="num">{{ num0.format(row.activity.completed_parts) }}</td>
              <td class="num">
                <span v-if="row.activity.part_length_m != null" class="lr-bar-cell">
                  <span class="lr-mini-bar teal"><i :style="{ width: barWidth(row.activity.part_length_m) }" /></span>
                  <span>{{ fmtLen(row.activity.part_length_m) }}</span>
                </span>
                <span v-else>—</span>
              </td>
              <td class="num">{{ fmtLen(row.cut_length_m) }}</td>
              <td class="num">{{ row.activity.utilization === null ? '—' : machineTime(row.activity.running) }}</td>
              <td class="num">{{ fmtUtil(row.activity.utilization) }}</td>
              <td class="num">{{ coverageLabel(row.activity.coverage) }}</td>
            </tr>
          </tbody>
          <tfoot v-if="monthly">
            <tr>
              <td class="idx">汇总</td>
              <td>{{ rows.length }} 个月</td>
              <td class="num">{{ num0.format(monthly.summary.activity.completed_parts) }}</td>
              <td class="num">{{ fmtLen(monthly.summary.activity.part_length_m) }}</td>
              <td class="num">{{ fmtLen(monthly.summary.cut_length_m) }}</td>
              <td class="num">{{ monthly.summary.activity.utilization === null ? '—' : machineTime(monthly.summary.activity.running) }}</td>
              <td class="num">{{ fmtUtil(monthly.summary.activity.utilization) }}</td>
              <td class="num">{{ coverageLabel(monthly.summary.activity.coverage) }}</td>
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

    <p v-if="monthly?.summary.activity.missing_length_count" class="pc-m-note" role="status">
      零件切割长度按已有采集数据汇总，另有 {{ monthly.summary.activity.missing_length_count }} 条记录缺少长度。
    </p>
    <p v-if="error && rows.length" class="pc-m-err" role="alert">{{ error }}</p>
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
  --pm-fg-2: light-dark(#374151, #d4d4d8);
  --pm-fg-3: light-dark(#64748b, #9ca3af);
  --pm-teal: light-dark(#0d9488, #2dd4bf);
  --pm-sky: light-dark(#0284c7, #38bdf8);
  --pm-warn: light-dark(#b45309, #fbbf24);
  --pm-err: light-dark(#b91c1c, #fca5a5);
  --pm-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  font-variant-numeric: tabular-nums lining-nums;
}
.pc-m-card { background: var(--pm-card); border: 1px solid var(--pm-border); border-radius: 14px; overflow: hidden; }
.pc-m-hd { padding: 13px 18px; border-bottom: 1px solid var(--pm-border); display: flex; align-items: center; justify-content: space-between; }
.pc-m-hd h2 { margin: 0; font-size: 14.5px; font-weight: 650; color: var(--pm-fg); }
.pc-m-meta { font-size: 12px; color: var(--pm-fg-3); }

.pc-m-chart-wrap { padding: 12px 18px 8px; border-bottom: 1px solid var(--pm-border); }
.pc-m-chart-hd { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 4px; }
.pc-m-legend { display: inline-flex; align-items: center; gap: 13px; font-size: 12px; color: var(--pm-fg-3); }
.pc-m-legend span { display: inline-flex; align-items: center; gap: 6px; }
.pc-m-legend i { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.pc-m-legend i.is-teal { background: var(--pm-teal); }
.pc-m-legend i.is-sky { background: var(--pm-sky); }
.pc-m-chart { height: 220px; min-width: 0; }
.pc-m-chart :deep(.report-chart) { height: 100%; min-height: 204px; }

.pc-m-state { min-height: 160px; display: flex; align-items: center; justify-content: center; gap: 10px; font-size: 13px; color: var(--pm-fg-3); padding: 24px; }
.pc-m-state.is-error { color: var(--pm-err); }
.pc-retry-btn { appearance: none; border: 1px solid var(--pm-border-strong); background: var(--pm-card); color: var(--pm-fg-2); font: inherit; font-size: 12px; height: 28px; padding: 0 10px; border-radius: 7px; cursor: pointer; }

.pc-tbl-scroll { overflow-x: auto; scrollbar-width: thin; scrollbar-color: transparent transparent; }
.pc-m-embed:hover .pc-tbl-scroll, .pc-m-card:hover .pc-tbl-scroll { scrollbar-color: var(--pm-scroll) transparent; }
.pc-tbl-scroll::-webkit-scrollbar { width: 6px; height: 6px; }
.pc-tbl-scroll::-webkit-scrollbar-thumb { background: transparent; border-radius: 99px; }
.pc-m-embed:hover .pc-tbl-scroll::-webkit-scrollbar-thumb, .pc-m-card:hover .pc-tbl-scroll::-webkit-scrollbar-thumb { background: var(--pm-scroll); }

.lr-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.lr-dt thead th { padding: 10px 12px; border-bottom: 1px solid var(--pm-border); text-align: left; font-size: 12px; font-weight: 600; color: var(--pm-fg-2); white-space: nowrap; background: var(--pm-tfoot); }
.lr-dt th.num, .lr-dt td.num { text-align: right; }
.lr-dt th.idx, .lr-dt td.idx { text-align: center; padding-left: 10px; padding-right: 10px; color: var(--pm-fg-3); }
.lr-dt tbody td { height: 43px; padding: 0 12px; border-bottom: 1px solid var(--pm-border); color: var(--pm-fg-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lr-dt tbody tr:last-child td { border-bottom: 0; }
.lr-dt tbody tr:hover td { background: var(--pm-hover); }
.lr-dt td.primary { color: var(--pm-fg); font-weight: 600; }
.lr-dt tfoot td { height: 40px; padding: 0 12px; border-top: 1px solid var(--pm-border-strong); background: var(--pm-tfoot); font-size: 13px; font-weight: 650; color: var(--pm-fg); }
.lr-th-dot { display: inline-block; width: 6px; height: 6px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
.lr-th-dot.teal { background: var(--pm-teal); }
.lr-th-dot.sky { background: var(--pm-sky); }
.lr-bar-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.lr-bar-cell > span:last-child { min-width: 56px; text-align: right; color: var(--pm-fg); font-weight: 600; }
.lr-mini-bar { width: 42px; height: 4.5px; border-radius: 99px; background: var(--pm-slot); overflow: hidden; flex-shrink: 0; }
.lr-mini-bar i { display: block; height: 100%; border-radius: 99px; background: var(--pm-teal); }

.lr-pager { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 18px; border-top: 1px solid var(--pm-border); font-size: 12px; color: var(--pm-fg-3); }
.lr-pg-left { white-space: nowrap; }
.lr-pg-nav { display: flex; align-items: center; gap: 3px; }
.lr-pg-btn { appearance: none; border: 1px solid transparent; background: transparent; color: var(--pm-fg-2); font: inherit; font-size: 12px; min-width: 26px; height: 26px; padding: 0 6px; border-radius: 6px; cursor: pointer; }
.lr-pg-btn:hover:not(:disabled) { background: var(--pm-hover); color: var(--pm-fg); }
.lr-pg-btn.active { background: var(--pm-slot); border-color: var(--pm-border); color: var(--pm-fg); font-weight: 600; }
.lr-pg-btn:disabled { opacity: .35; cursor: not-allowed; }
.pc-m-note { margin: 0; padding: 8px 18px; font-size: 12px; color: var(--pm-fg-3); border-top: 1px solid var(--pm-border); }
.pc-m-err { margin: 0; padding: 8px 18px; font-size: 12px; color: var(--pm-warn); border-top: 1px solid var(--pm-border); }
.pc-m-status:empty { display: none; }
</style>
