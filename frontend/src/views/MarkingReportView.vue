<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { Clock3 } from '@lucide/vue'
import { toast } from 'vue-sonner'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'
import MarkingTimeline from '@/components/marking/MarkingTimeline.vue'
import MarkingTrends from '@/components/marking/MarkingTrends.vue'
import { analyzeSample } from '@/components/marking/analysis'
import { elapsed, example, markingReport, numberText } from '@/components/marking/report'
import { formatChineseMonth, formatSeconds } from '@/utils/dateDisplay'

const monthly = ref(false)
const hover = ref(-1)
const held = ref(-1)
const selected = computed(() => hover.value < 0 ? held.value : hover.value)
const report = shallowRef(markingReport(example, example.date, example.date))
const analysis = shallowRef(analyzeSample(report.value))
const stamp = example.date.slice(5)
const kpis = computed(() => {
  const { tasks, length, fullDetail, seconds, utilization } = report.value
  return [
    ['划线长度', numberText(length), 'm'],
    ['拼板张数', fullDetail ? String(tasks.length) : '—', '张'],
    ['加工时间', seconds === null ? '—' : formatSeconds(seconds), ''],
    ['厂家稼动率', numberText(utilization), '%'],
  ]
})

const timeSegments = computed(() => {
  const sample = report.value.timeSample
  if (!sample) return []
  return [
    { key: 'running', label: '运行', seconds: sample.running },
    { key: 'idle', label: '空闲', seconds: sample.idle },
    { key: 'error', label: '故障', seconds: sample.error },
  ]
})

function apply({ startDate, endDate }: { startDate: string; endDate: string }) {
  report.value = markingReport(example, startDate, endDate)
}
watch(report, value => {
  held.value = hover.value = -1
  analysis.value = analyzeSample(value)
})
function refresh() {
  apply({ startDate: report.value.start, endDate: report.value.end })
  toast.success('已重新读取本地示例')
}
function reanalyze() {
  analysis.value = analyzeSample(report.value)
  toast.success('已按当前区间重新计算示例分析')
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
        <DualDateRangePicker :start-date="report.start" :end-date="report.end" :anchor-date="example.date" @apply="apply" />
        <button data-slot="pc-submit" class="pc-btn-primary" @click="refresh">更新报表</button>
      </div>
    </header>
    <section class="pc-card">
      <header class="pc-card-hd">
        <h2>{{ report.start === report.end ? '当日' : '区间' }}生产概况</h2>
        <span class="pc-hd-meta stamp"><Clock3 :size="13" />示例数据 · 截至 {{ example.date }} {{ example.asOf }}</span>
      </header>
      <div class="pc-kpi-strip">
        <div v-for="([title, value, unit], i) in kpis" :key="title" class="pc-kpi-cell" :class="{ 'is-primary': i === 0, 'is-teal': i === 3 }">
          <div class="pc-kpi-top">{{ title }}</div>
          <div class="pc-kpi-val"><strong>{{ value }}</strong><small v-if="unit && value !== '—'">{{ unit }}</small></div>
        </div>
      </div>
      <section v-if="report.timeSample" class="equipment" aria-label="设备工时">
        <header>
          <h2>开机时间 <strong>{{ formatSeconds(report.timeSample.powered) }}</strong></h2>
          <span>单时段 · <time :datetime="example.date + 'T' + report.timeSample.time">{{ stamp }} {{ report.timeSample.time }}</time></span>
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
                <span v-if="part.key === 'running'">（含划线 {{ formatSeconds(report.timeSample.marking) }}）</span>
              </dd>
            </div>
          </dl>
        </div>
      </section>
      <MarkingTimeline
        v-if="report.tasks.length" :tasks="report.tasks" :selected="selected"
        :label="report.fullDetail ? '' : stamp + ' 样本'" @select="select" @hover="hover = $event"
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
        <span v-if="monthly" class="pc-hd-meta">厂家月报示例</span>
        <span v-else-if="report.tasks.length && !report.fullDetail" class="pc-hd-meta">仅 {{ stamp }} 有任务明细</span>
      </div>
      <template v-if="monthly">
        <MarkingTrends :report="report" monthly />
        <div class="rs-tbl-scroll">
          <table class="lr-dt" aria-label="近12个月生产统计">
            <thead><tr>
              <th>生产月份</th><th class="num"><i class="lr-th-dot teal" />划线长度（m）</th>
              <th class="num">拼板张数（张）</th><th class="num">加工时间</th><th class="num">设备稼动率</th><th class="num">数据状态</th>
            </tr></thead>
            <tbody>
              <tr v-for="{ month, reading } in [...report.months].reverse()" :key="month">
                <td class="primary">{{ formatChineseMonth(month) }}</td>
                <td class="num">{{ numberText(reading?.length ?? null) }}</td>
                <td class="num">—</td><td class="num">—</td>
                <td class="num">{{ reading ? numberText(reading.utilization) + '%' : '—' }}</td>
                <td class="num">{{ reading ? '截至 ' + stamp + ' ' + example.asOf : '暂无样本' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <div v-else-if="!report.tasks.length" class="empty">所选区间暂无任务明细样本</div>
      <div v-else class="rs-tbl-scroll">
        <table class="lr-dt" aria-label="划线生产明细">
          <thead><tr>
            <th>船号</th><th>分段</th><th>程序名</th><th class="num"><i class="lr-th-dot teal" />划线长度（m）</th>
            <th class="center">开始时间</th><th class="center">结束时间</th><th class="num">加工时间</th>
          </tr></thead>
          <tbody>
            <tr
              v-for="(task, i) in report.tasks" :key="i" class="task" tabindex="0" :class="{ selected: selected === i }"
              @click="select(i)" @mouseenter="hover = i" @mouseleave="hover = -1" @keydown.enter="select(i)" @keydown.space.prevent="select(i)"
            >
              <td>{{ task.ship }}</td><td>{{ task.section }}</td><td class="primary" :title="task.program">{{ task.program }}</td>
              <td class="num">{{ numberText(task.length) }}</td>
              <td class="center">{{ stamp }} {{ formatSeconds(task.start) }}</td>
              <td class="center">{{ stamp }} {{ formatSeconds(task.end) }}</td>
              <td class="num">{{ formatSeconds(elapsed(task)) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <ReportAnalysis
      :analysis="null" :marking-sample="analysis" :loading="false" :ready="!!analysis"
      empty-message="所选区间暂无样本可供分析。" @reload="reanalyze"
    />
  </div>
</template>

<style scoped src="../assets/production-output.css"></style>
<style scoped>
.marking { --chart-grid: light-dark(#e6eaf0, #38383d); --tint: light-dark(#effaf8, #153836); }
.marking .pc-kpi-top { font-size: 13px; color: var(--rs-fg-3); }
.marking .pc-card-hd { padding-block: 10px; }
.marking .pc-kpi-cell { gap: 5px; padding-block: 12px 13px; }
.marking .pc-kpi-val strong { font-size: clamp(28px, 2.35cqi, 38px); }
.stamp { display: inline-flex; align-items: center; gap: 6px; }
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
