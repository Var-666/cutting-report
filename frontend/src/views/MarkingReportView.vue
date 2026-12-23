<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { reportToday } from '@/api/reportDates'
import { markingSource } from '@/api/marking'
import { useReportSeries } from '@/composables/useReportSeries'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'
import MarkingTimeline from '@/components/marking/MarkingTimeline.vue'
import MarkingTrends from '@/components/marking/MarkingTrends.vue'
import { analyzeMarking } from '@/components/marking/analysis'
import { markingReport, numberText, stamp } from '@/components/marking/report'
import { formatChineseMonth, formatSeconds } from '@/utils/dateDisplay'

const monthly = ref(false)
const hover = ref(-1)
const held = ref(-1)
const selected = computed(() => hover.value < 0 ? held.value : hover.value)
const today = reportToday()
const period = shallowRef({ start: today, end: today })
const { data, loading, error, retry } = useReportSeries(() => markingSource(period.value), () => 0, () => true)
const history = useReportSeries(() => markingSource('monthly'), () => 0, () => monthly.value)
const report = computed(() => data.value ? markingReport(data.value) : null)
const months = computed(() => history.data.value ? markingReport(history.data.value) : null)
const analysis = computed(() => report.value && analyzeMarking(report.value))
const page = ref(1)
const pageSize = 20
const pageTasks = computed(() => report.value?.tasks.slice((page.value - 1) * pageSize, page.value * pageSize) ?? [])
const kpis = computed(() => {
  if (!report.value) return []
  const { sheets, length, seconds, utilization } = report.value
  return [
    ['划线长度', numberText(length), 'm'],
    ['拼板张数', sheets === null ? '—' : String(sheets), '张'],
    ['加工时间', seconds === null ? '—' : formatSeconds(seconds), ''],
    ['设备稼动率', numberText(utilization), '%'],
  ]
})

const timeSegments = computed(() => {
  const equipment = report.value?.equipment
  if (!equipment) return []
  return [
    { key: 'running', label: '运行', seconds: equipment.running },
    { key: 'idle', label: '空闲', seconds: equipment.idle },
    { key: 'error', label: '故障', seconds: equipment.error },
  ]
})

function apply({ startDate, endDate }: { startDate: string; endDate: string }) {
  if (period.value.start === startDate && period.value.end === endDate) return refresh()
  period.value = { start: startDate, end: endDate }
}
watch([page, report], () => { held.value = hover.value = -1 })
watch(period, () => { page.value = 1 })
watch(report, value => {
  if (value) page.value = Math.max(1, Math.min(page.value, Math.ceil(value.tasks.length / pageSize)))
})
async function refresh() {
  await Promise.all([retry(), monthly.value && history.retry()])
}
function select(i: number) {
  held.value = held.value === i ? -1 : i
}
</script>

<template>
  <div class="pc-page marking" @keydown.esc="held = -1">
    <header class="pc-hero">
      <div class="pc-hero-left">
        <h1>划线机生产报表</h1>
        <span class="pc-line-chip"><i />华联划线机</span>
      </div>
      <div class="pc-query-bar" role="search" aria-label="划线机查询条件">
        <DualDateRangePicker :start-date="period.start" :end-date="period.end" @apply="apply" />
        <button data-slot="pc-submit" class="pc-btn-primary" :disabled="loading" @click="refresh">{{ loading ? '读取中…' : '更新报表' }}</button>
      </div>
    </header>
    <ReportPanelState v-if="error" type="error" :title="error" action-label="重试" @action="refresh" />
    <ReportPanelState v-else-if="!report" :type="loading ? 'loading' : 'empty'" :title="loading ? '划线机数据准备中…' : '划线机接口未配置'" />
    <template v-if="report">
      <section class="pc-card">
        <header class="pc-card-hd">
          <h2>{{ report.start === report.end ? '当日' : '区间' }}生产概况</h2>
          <ReportDataStatus :meta="report.meta" status-only show-data-time />
        </header>
        <div class="pc-kpi-strip">
          <div v-for="([title, value, unit], i) in kpis" :key="title" class="pc-kpi-cell" :class="{ 'is-primary': i === 0, 'is-teal': i === 3 }">
            <div class="pc-kpi-top">{{ title }}</div>
            <div class="pc-kpi-val"><strong>{{ value }}</strong><small v-if="unit && value !== '—'">{{ unit }}</small></div>
          </div>
        </div>
        <section v-if="report.equipment" class="equipment" aria-label="设备工时">
          <header>
            <h2>开机时间 <strong>{{ formatSeconds(report.equipment.powered) }}</strong></h2>
          </header>
          <div class="distribution">
            <div class="time-bar" aria-hidden="true">
              <i v-for="part in timeSegments" :key="part.key" :class="part.key" :style="{ flexGrow: part.seconds }" />
            </div>
            <dl>
              <div v-for="part in timeSegments" :key="part.key" :class="part.key">
                <dt>{{ part.label }}</dt>
                <dd>
                  {{ formatSeconds(part.seconds) }}
                  <span v-if="part.key === 'running'">（含划线 {{ formatSeconds(report.equipment.marking) }}）</span>
                </dd>
              </div>
            </dl>
          </div>
        </section>
        <MarkingTimeline
          v-if="pageTasks.length" :tasks="pageTasks" :selected="selected"
          :label="report.hourly ? '' : period.start + ' 至 ' + period.end" @select="select" @hover="hover = $event"
        />
      </section>

      <section class="pc-charts-grid"><MarkingTrends :report="report" /></section>

      <section class="pc-card">
        <div class="rs-tab-bar">
          <div class="rs-tabs" role="tablist" aria-label="报表明细与月度统计">
            <button role="tab" data-slot="pc-tab" :aria-selected="!monthly" @click="monthly = false">
              划线生产明细 <span v-if="report.tasks.length" class="rs-tab-count">{{ report.tasks.length }}</span>
            </button>
            <button role="tab" data-slot="pc-tab" :aria-selected="monthly" @click="monthly = true">近 12 个月生产统计</button>
          </div>
        </div>
        <template v-if="monthly">
          <ReportPanelState v-if="history.error.value" type="error" :title="history.error.value" action-label="重试" @action="history.retry()" />
          <ReportPanelState v-else-if="!months" :type="history.loading.value ? 'loading' : 'empty'" :title="history.loading.value ? '月度数据准备中…' : '划线机接口未配置'" />
          <template v-if="months">
            <ReportDataStatus :meta="months.meta" status-only />
            <MarkingTrends :report="months" monthly />
            <div class="rs-tbl-scroll">
              <table class="lr-dt" aria-label="近12个月生产统计">
                <thead><tr>
                  <th>生产月份</th><th class="num"><i class="lr-th-dot teal" />划线长度（m）</th>
                  <th class="num">拼板张数（张）</th><th class="num">加工时间</th><th class="num">设备稼动率</th><th class="num">数据状态</th>
                </tr></thead>
                <tbody>
                  <tr v-for="row in [...months.periods].reverse()" :key="row.period">
                    <td class="primary">{{ formatChineseMonth(row.period) }}</td>
                    <td class="num">{{ numberText(row.length) }}</td>
                    <td class="num">{{ row.sheets ?? '—' }}</td><td class="num">{{ row.seconds === null ? '—' : formatSeconds(row.seconds) }}</td>
                    <td class="num">{{ row.utilization !== null ? numberText(row.utilization) + '%' : '—' }}</td>
                    <td class="num">{{ row.sheets === null && !row.equipment ? '暂无记录' : row.period === months.end.slice(0, 7) ? '本月累计' : '已统计' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </template>
        <div v-else-if="!report.tasks.length" class="empty">所选区间暂无完工任务</div>
        <div v-else class="rs-tbl-scroll">
          <table class="lr-dt" aria-label="划线生产明细">
            <thead><tr>
              <th>船号</th><th>分段</th><th>程序名</th><th class="num"><i class="lr-th-dot teal" />划线长度（m）</th>
              <th class="center">开始时间</th><th class="center">结束时间</th><th class="num">加工时间</th>
            </tr></thead>
            <tbody>
              <tr
                v-for="(task, i) in pageTasks" :key="i" class="task" tabindex="0" :class="{ selected: selected === i }"
                @click="select(i)" @mouseenter="hover = i" @mouseleave="hover = -1" @keydown.enter="select(i)" @keydown.space.prevent="select(i)"
              >
                <td>{{ task.ship }}</td><td>{{ task.section }}</td><td class="primary" :title="task.program">{{ task.program }}</td>
                <td class="num">{{ numberText(task.length) }}</td>
                <td class="center">{{ stamp(task.started_at) }}</td>
                <td class="center">{{ stamp(task.finished_at) }}</td>
                <td class="num">{{ formatSeconds(task.seconds) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="!monthly && report.tasks.length > pageSize" class="lr-pager">
          <span>第 {{ page }} / {{ Math.ceil(report.tasks.length / pageSize) }} 页</span>
          <div class="lr-pg-nav">
            <button class="lr-pg-btn" aria-label="上一页" :disabled="page === 1" @click="page--">‹</button>
            <button class="lr-pg-btn" aria-label="下一页" :disabled="page * pageSize >= report.tasks.length" @click="page++">›</button>
          </div>
        </div>
      </section>

      <ReportAnalysis
        :analysis="null" :marking-analysis="analysis" :loading="loading" :ready="!!analysis"
        empty-message="所选区间暂无完工任务" @reload="refresh"
      />
    </template>
  </div>
</template>

<style scoped src="../assets/production-output.css"></style>
<style scoped>
.marking { --chart-grid: light-dark(#e6eaf0, #38383d); --tint: light-dark(#effaf8, #153836); }
.marking .pc-kpi-top { font-size: 13px; color: var(--rs-fg-3); }
.marking .pc-card-hd { padding-block: 10px; }
.marking .pc-kpi-cell { gap: 5px; padding-block: 12px 13px; }
.marking .pc-kpi-val strong { font-size: clamp(28px, 2.35cqi, 38px); }
.task { cursor: pointer; }
.task.selected td { background: var(--tint); }
.lr-dt { min-width: 875px; }
.empty { text-align: center; padding: 48px; color: var(--pp-fg-3); }
.equipment {
  display: grid;
  grid-template-columns: 1fr 3fr;
  align-items: center;
  padding-block: 12px;
  border-bottom: 1px solid var(--pp-border);
  font-size: 12px;
  color: var(--pp-fg-3);
}
.equipment header, .distribution { padding-inline: clamp(20px, 1.6cqi, 30px); }
.equipment h2 { display: flex; align-items: baseline; gap: 10px; font-size: 13px; font-weight: 500; color: var(--pp-fg-2); }
.equipment strong { font-size: 17px; font-weight: 650; color: var(--pp-fg); }
.equipment header > span { display: block; margin-top: 2px; }
.running { --segment: var(--pp-teal); }
.idle { --segment: light-dark(#a4bbda, #7292b8); }
.error { --segment: light-dark(#ed9754, #f6ac71); }
.time-bar { display: flex; height: 10px; overflow: hidden; border-radius: 4px; background: var(--pp-slot); }
.time-bar i { flex-basis: 0; background: var(--segment); }
.time-bar i + i { box-shadow: inset 2px 0 var(--pp-card); }
.equipment dl { display: flex; justify-content: space-between; gap: 6px 14px; flex-wrap: wrap; margin-top: 8px; }
.equipment dl > div, .equipment dt { display: flex; align-items: center; gap: 6px; }
.equipment dt::before { content: ''; height: 8px; width: 8px; border-radius: 2px; background: var(--segment); }
.equipment dd { font-size: 13px; font-weight: 600; color: var(--pp-fg-2); }
.equipment dd span { font-size: 12px; font-weight: 400; color: var(--pp-fg-3); }
@container admin-main (width < 820px) {
  .equipment { grid-template-columns: 1fr; gap: 10px; }
  .equipment header { display: flex; align-items: baseline; justify-content: space-between; }
}
</style>
