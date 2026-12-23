<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import type { WeldingReport } from '@/types/welding'
import { computed, useId } from 'vue'
import { useReportSeries } from '@/composables/useReportSeries'
import { offsetReportDate } from '@/api/reportDates'
import { weldingReportSource } from '@/api/welding'
import { weldingProcessOption, weldingProductionTrendOption } from '@/utils/weldingChartOptions'
import { weldingProcessRows } from '@/utils/weldingReport'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import ReportChart from '@/components/reports/AsyncReportChart'

const { report, today, lineId, projectNo, deviceNo, refresh, active } = defineProps<{
  report: Pick<WeldingReport<'jobs'>, 'summary' | 'daily' | 'project_output'> | null
  appliedLabel: string
  today: string; lineId: string; projectNo: string; deviceNo: string; refresh: number; active: boolean
}>()

const vars = useChartPalette()
const id = useId()

const weekDates = computed(() => Array.from({ length: 7 }, (_, index) => offsetReportDate(today, index - 6)))
const { data: week, loading: weekLoading, error: weekError, retry: retryWeek } = useReportSeries<WeldingReport<'jobs'>>(
  () => weldingReportSource('dashboard', {
    start: weekDates.value[0], end: today, project_no: projectNo, device_no: deviceNo,
  }, lineId), () => refresh, () => active)

const trendSummary = computed(() => week.value?.summary)
const trendRows = computed(() => {
  if (!week.value) return []
  const days = new Map(week.value.daily.map(row => [row.production_date, row]))
  return weekDates.value.map(production_date => days.get(production_date) ?? {
    production_date, weld_length_m: 0, involved_part_count: 0, working_hours: 0,
  })
})
const trendOption = computed(() => weldingProductionTrendOption(trendRows.value, vars.value, false))
const weekRangeLabel = computed(() => `${weekDates.value[0].slice(5)} 至 ${today.slice(5)}`)

const fmt1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const fmt0 = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })

const projectLimit = 6
const projectOutput = computed(() => (report?.project_output ?? []).slice(0, projectLimit).map(row => ({
  ...row,
  code: row.project_no || (row.project_status === 'ambiguous' ? '待核实' : '未归属'),
  name: row.project_no
    ? (row.project_name && row.project_name !== row.project_no ? row.project_name : '')
    : (row.project_status === 'ambiguous' ? '归属待核实' : '未关联项目'),
  unassigned: !row.project_no,
})))
const maxProjectLength = computed(() => Math.max(1, ...projectOutput.value.map(r => r.weld_length_m)))

const processColors = ['#0d9488', '#0284c7', '#d97706', '#7c3aed', '#64748b']
const processes = computed(() => (report ? weldingProcessRows(report.summary) : [])
  .flatMap((row, index) => row.length !== null && row.length > 0
    ? [{ ...row, length: row.length, color: processColors[index] ?? '#64748b' }] : []))
const processTotal = computed(() => report?.summary.weld_length_m ?? 0)
const processChart = computed(() => weldingProcessOption(
  processes.value,
  processes.value.map(row => row.color),
  vars.value.cardColor,
))
</script>

<template>
  <div class="wd-charts">
    <!-- 近 7 天焊接趋势：双轴半透明渐变柱状图 -->
    <section class="wd-panel wd-trend-panel" :aria-labelledby="id + '-trend'">
      <header class="wd-panel-hd">
        <div class="wd-panel-title">
          <h2 :id="id + '-trend'">近 7 天焊接趋势</h2>
          <span class="wd-panel-meta">{{ weekRangeLabel }}</span>
        </div>
        <div v-if="trendSummary" class="wd-legend" aria-label="近七天汇总">
          <span><i class="is-teal" />焊接长度 <b>{{ fmt1.format(trendSummary.weld_length_m) }} m</b></span>
          <span><i class="is-sky" />焊接件数 <b>{{ fmt0.format(trendSummary.involved_part_count) }} 件</b></span>
        </div>
      </header>
      <div class="wd-trend-body">
        <div v-if="weekLoading && !week" class="wd-chart-state" role="status">正在读取最近 7 天焊接数据…</div>
        <div v-else-if="weekError && !trendRows.length" class="wd-chart-state is-error">
          <span>{{ weekError }}</span>
          <button type="button" class="wd-retry-btn" @click="retryWeek()">重试</button>
        </div>
        <ReportChart v-else-if="trendRows.length" :option="trendOption" label="近 7 天焊接长度与件数趋势" aria-hidden="true" />
      </div>
      <div v-if="!weekError && week" class="wd-chart-status">
        <ReportDataStatus status-only :meta="week.meta" />
      </div>
      <ReportFeedback
        v-else-if="weekError && trendRows.length"
        type="warning"
        title="最近 7 天趋势更新失败"
        :message="weekError"
        action-label="重试"
        @action="retryWeek()"
      />
    </section>

    <!-- 项目焊接产出 + 焊接工艺长度占比 -->
    <div v-if="report?.daily.length" class="wd-breakdown-grid">
      <section class="wd-panel" :aria-labelledby="id + '-projects'">
        <header class="wd-panel-hd">
          <h2 :id="id + '-projects'">项目焊接产出</h2>
          <span class="wd-panel-meta">
            {{ (report.project_output?.length ?? 0) > projectLimit ? `前 ${projectLimit} 组` : `${projectOutput.length} 组` }}
          </span>
        </header>
        <ul v-if="projectOutput.length" class="wd-proj-list">
          <li v-for="row in projectOutput" :key="`${row.project_status}:${row.project_no ?? ''}`">
            <div class="wd-proj-name">
              <span class="wd-proj-code" :class="{ 'is-unassigned': row.unassigned }">{{ row.code }}</span>
              <span v-if="row.name" class="wd-proj-text" :class="{ 'is-muted': row.unassigned }" :title="row.name">{{ row.name }}</span>
            </div>
            <div class="wd-proj-track" aria-hidden="true">
              <span :class="{ 'is-muted': row.unassigned }" :style="{ width: `${Math.min(100, (row.weld_length_m / maxProjectLength) * 100)}%` }" />
            </div>
            <strong class="wd-proj-len">{{ fmt1.format(row.weld_length_m) }}<small>m</small></strong>
            <span class="wd-proj-sub">{{ fmt1.format(row.welding_time) }} h · {{ fmt0.format(row.involved_part_count) }} 件</span>
          </li>
        </ul>
        <ReportPanelState v-else title="暂无项目产出数据" />
      </section>

      <section class="wd-panel" :aria-labelledby="id + '-processes'">
        <header class="wd-panel-hd">
          <h2 :id="id + '-processes'">焊接工艺长度占比</h2>
          <span class="wd-panel-meta">{{ processes.length }} 类工艺</span>
        </header>
        <div v-if="processes.length" class="wd-donut-wrap">
          <div class="wd-donut-box">
            <ReportChart :option="processChart" label="焊接工艺长度占比" aria-hidden="true" />
            <div class="wd-donut-center">
              <span>合计</span>
              <strong :title="`${fmt1.format(processTotal)} m`">{{ fmt1.format(processTotal) }}</strong>
              <small>m</small>
            </div>
          </div>
          <ul class="wd-donut-legend">
            <li v-for="row in processes" :key="row.key">
              <i :style="{ backgroundColor: row.color }" aria-hidden="true" />
              <span class="wd-dl-name">{{ row.name }}</span>
              <strong class="wd-dl-val">{{ fmt1.format(row.length) }}<small>m</small></strong>
              <span class="wd-dl-pct">{{ processTotal > 0 ? `${((row.length / processTotal) * 100).toFixed(1)}%` : '—' }}</span>
            </li>
          </ul>
        </div>
        <ReportPanelState v-else title="暂无有效工艺焊接长度" />
      </section>
    </div>
  </div>
</template>

<style scoped>
.wd-charts {
  --wc-card: light-dark(#ffffff, #1c1c1f);
  --wc-muted: light-dark(#f9fafb, #222226);
  --wc-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .08));
  --wc-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --wc-track: light-dark(rgb(15 23 42 / .065), rgb(255 255 255 / .09));
  --wc-fg: light-dark(#111827, #f3f3f5);
  --wc-fg-2: light-dark(#374151, #d4d4d8);
  --wc-fg-3: light-dark(#64748b, #9ca3af);
  --wc-teal: light-dark(#0d9488, #2dd4bf);
  --wc-teal-top: light-dark(rgb(13 148 136 / .62), rgb(45 212 191 / .65));
  --wc-sky: light-dark(#0284c7, #38bdf8);
  --wc-err: light-dark(#b91c1c, #fca5a5);
  --wc-shadow: light-dark(0 1px 2px rgb(15 23 42 / .03), 0 1px 2px rgb(0 0 0 / .28));

  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  font-variant-numeric: tabular-nums lining-nums;
}
.wd-panel {
  background: var(--wc-card);
  border: 1px solid var(--wc-border);
  border-radius: 14px;
  box-shadow: var(--wc-shadow);
  overflow: hidden;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.wd-panel-hd {
  padding: 13px 18px;
  border-bottom: 1px solid var(--wc-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.wd-panel-title { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.wd-panel-hd h2 { margin: 0; font-size: 15px; font-weight: 650; letter-spacing: -0.01em; color: var(--wc-fg); }
.wd-panel-meta { font-size: 12px; color: var(--wc-fg-3); }

.wd-legend { display: inline-flex; align-items: center; gap: 14px; font-size: 12px; color: var(--wc-fg-3); }
.wd-legend span { display: inline-flex; align-items: center; gap: 6px; }
.wd-legend i { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.wd-legend i.is-teal { background: var(--wc-teal); }
.wd-legend i.is-sky { background: var(--wc-sky); }
.wd-legend b { color: var(--wc-fg); font-weight: 650; }

.wd-trend-body { padding: 8px 14px 10px; height: clamp(244px, 17cqi, 340px); min-width: 0; }
.wd-trend-body :deep(.report-chart) { height: 100%; min-height: 224px; }
.wd-chart-state {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 13px;
  color: var(--wc-fg-3);
}
.wd-chart-state.is-error { color: var(--wc-err); }
.wd-retry-btn {
  appearance: none;
  border: 1px solid var(--wc-border-strong);
  background: var(--wc-card);
  color: var(--wc-fg-2);
  font: inherit;
  font-size: 12px;
  height: 28px;
  padding: 0 10px;
  border-radius: 7px;
  cursor: pointer;
}
.wd-chart-status:empty { display: none; }

.wd-breakdown-grid { display: grid; grid-template-columns: minmax(0, 1.18fr) minmax(0, 1fr); gap: 14px; }

.wd-proj-list {
  list-style: none;
  margin: 0;
  padding: 14px 18px 16px;
  display: grid;
  gap: 13px;
  flex: 1;
  align-content: center;
}
.wd-proj-list li {
  display: grid;
  grid-template-columns: minmax(110px, 1.25fr) minmax(80px, 1fr) 74px 106px;
  align-items: center;
  gap: 12px;
}
.wd-proj-name { display: flex; align-items: center; gap: 8px; min-width: 0; }
.wd-proj-code {
  font-family: ui-monospace, 'SF Mono', Menlo, monospace;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--wc-fg-2);
  background: var(--wc-muted);
  border: 1px solid var(--wc-border);
  padding: 1px 6px;
  border-radius: 5px;
  flex: none;
}
.wd-proj-code.is-unassigned { color: var(--wc-fg-3); font-family: inherit; }
.wd-proj-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--wc-fg); font-weight: 500; font-size: 13px; }
.wd-proj-text.is-muted { color: var(--wc-fg-3); font-weight: 400; }
.wd-proj-track { height: 6px; border-radius: 99px; background: var(--wc-track); overflow: hidden; }
.wd-proj-track > span {
  display: block;
  height: 100%;
  border-radius: 99px;
  background: linear-gradient(90deg, var(--wc-teal-top), var(--wc-teal));
}
.wd-proj-track > span.is-muted { opacity: 0.52; }
.wd-proj-len { text-align: right; font-weight: 650; font-size: 13px; color: var(--wc-fg); white-space: nowrap; }
.wd-proj-len small { font-weight: 450; color: var(--wc-fg-3); margin-left: 2px; font-size: 11.5px; }
.wd-proj-sub { text-align: right; font-size: 11.5px; color: var(--wc-fg-3); white-space: nowrap; }

.wd-donut-wrap {
  padding: 14px 20px 18px;
  display: grid;
  grid-template-columns: 152px minmax(0, 1fr);
  align-items: center;
  gap: 24px;
  flex: 1;
}
.wd-donut-box { position: relative; width: 152px; height: 152px; margin: 0 auto; }
.wd-donut-box :deep(.report-chart) { height: 100%; min-height: 0; }
.wd-donut-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  text-align: center;
}
.wd-donut-center span { font-size: 11px; color: var(--wc-fg-3); }
.wd-donut-center strong { font-size: 18px; font-weight: 700; color: var(--wc-fg); letter-spacing: -0.02em; line-height: 1.25; }
.wd-donut-center small { font-size: 11px; color: var(--wc-fg-3); }

.wd-donut-legend { list-style: none; margin: 0; padding: 0; display: grid; gap: 7px; }
.wd-donut-legend li {
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr) 74px 48px;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}
.wd-donut-legend i { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.wd-dl-name { color: var(--wc-fg-2); white-space: nowrap; }
.wd-dl-val { text-align: right; font-weight: 600; color: var(--wc-fg); white-space: nowrap; }
.wd-dl-val small { font-size: 11px; font-weight: 450; color: var(--wc-fg-3); margin-left: 2px; }
.wd-dl-pct { text-align: right; font-size: 12px; color: var(--wc-fg-3); white-space: nowrap; }

@media (max-width: 1120px) {
  .wd-breakdown-grid { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .wd-donut-wrap { grid-template-columns: 1fr; justify-items: center; }
  .wd-donut-legend { width: 100%; }
}
</style>
