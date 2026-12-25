<script setup lang="ts">
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import AppPagination from '@/components/common/AppPagination.vue'
import { Button } from '@/components/ui/button'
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

const monthlyColumns = [
  { key: 'c0', title: '生产月份', ...columnWidths.month },
  { key: 'c1', title: '划线长度（m）', ...columnWidths.length, align: 'right' },
  { key: 'c2', title: '拼板张数（张）', ...columnWidths.length, align: 'right' },
  { key: 'c3', title: '加工时间', ...columnWidths.metric, align: 'right' },
  { key: 'c4', title: '设备稼动率', ...columnWidths.metric, align: 'right' },
  { key: 'c5', title: '数据状态', ...columnWidths.status, align: 'right' },
] as const

const taskColumns = [
  { key: 'c0', title: '船号', ...columnWidths.code },
  { key: 'c1', title: '分段', ...columnWidths.code },
  { key: 'c2', title: '程序名', ...columnWidths.file },
  { key: 'c3', title: '划线长度（m）', ...columnWidths.length, align: 'right' },
  { key: 'c4', title: '开始时间', ...columnWidths.shortTime, align: 'center' },
  { key: 'c5', title: '结束时间', ...columnWidths.shortTime, align: 'center' },
  { key: 'c6', title: '加工时间', ...columnWidths.metric, align: 'right' },
] as const

function taskProps(_: (typeof pageTasks.value)[number], index: number) {
  return {
    tabindex: 0,
    class: ['cursor-pointer', { selected: selected.value === index }],
    'aria-selected': selected.value === index,
    onClick: () => select(index),
    onMouseenter: () => { hover.value = index },
    onMouseleave: () => { hover.value = -1 },
    onKeydown(event: KeyboardEvent) {
      if (event.key !== 'Enter' && event.key !== ' ') return
      event.preventDefault()
      select(index)
    },
  }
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
        <Button type="button" size="sm" data-slot="pc-submit" :disabled="loading" @click="refresh">{{ loading ? '读取中…' : '更新报表' }}</Button>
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

      <Tabs as="section" :model-value="monthly ? 'monthly' : 'tasks'" @update:model-value="monthly = $event === 'monthly'" activation-mode="manual" class="min-w-0 gap-0 pc-card">
        <div class="rs-tab-bar">
          <TabsList aria-label="报表明细与月度统计">
            <TabsTrigger value="tasks" data-slot="pc-tab">
              划线生产明细 <span v-if="report.tasks.length" class="rs-tab-count">{{ report.tasks.length }}</span>
            </TabsTrigger>
            <TabsTrigger value="monthly" data-slot="pc-tab">近 12 个月生产统计</TabsTrigger>
          </TabsList>
        </div>
        <TabsContent value="monthly">
          <ReportPanelState v-if="history.error.value" type="error" :title="history.error.value" action-label="重试" @action="history.retry()" />
          <ReportPanelState v-else-if="!months" :type="history.loading.value ? 'loading' : 'empty'" :title="history.loading.value ? '月度数据准备中…' : '划线机接口未配置'" />
          <template v-if="months">
            <ReportDataStatus :meta="months.meta" status-only />
            <MarkingTrends :report="months" monthly />
            <AppReportTable table-id="marking-monthly" aria-label="近12个月生产统计"
              :columns="monthlyColumns" :items="[...months.periods].reverse()" :row-key="row => row.period"
              :paginate="false" :max-height="null"
            >
              <template #header-c1><i class="lr-th-dot teal" />划线长度（m）</template>
              <template #c0="{ row }"><span class="font-medium">{{ formatChineseMonth(row.period) }}</span></template>
              <template #c1="{ row }">{{ numberText(row.length) }}</template>
              <template #c2="{ row }">{{ row.sheets ?? '—' }}</template>
              <template #c3="{ row }">{{ row.seconds === null ? '—' : formatSeconds(row.seconds) }}</template>
              <template #c4="{ row }">{{ row.utilization !== null ? numberText(row.utilization) + '%' : '—' }}</template>
              <template #c5="{ row }">{{ row.sheets === null && !row.equipment ? '暂无记录' : row.period === months.end.slice(0, 7) ? '本月累计' : '已统计' }}</template>
            </AppReportTable>
          </template>
        </TabsContent>
        <TabsContent value="tasks">
          <ReportPanelState v-if="!report.tasks.length" type="empty" title="所选区间暂无完工任务" />
          <AppReportTable table-id="marking-tasks" v-else aria-label="划线生产明细"
            :columns="taskColumns" :items="pageTasks" :row-key="task => task.rowKey"
            :paginate="false" :max-height="null" :page="page" :page-size="pageSize" :total="report.tasks.length"
            :row-props="taskProps"
          >
            <template #header-c3><i class="lr-th-dot teal" />划线长度（m）</template>
            <template #c0="{ row: task }">{{ task.ship }}</template>
            <template #c1="{ row: task }">{{ task.section }}</template>
            <template #c2="{ row: task }"><span class="font-medium" :title="task.program">{{ task.program }}</span></template>
            <template #c3="{ row: task }">{{ numberText(task.length) }}</template>
            <template #c4="{ row: task }">{{ stamp(task.started_at) }}</template>
            <template #c5="{ row: task }">{{ stamp(task.finished_at) }}</template>
            <template #c6="{ row: task }">{{ formatSeconds(task.seconds) }}</template>
          </AppReportTable>
          <div v-if="report.tasks.length > pageSize" class="lr-pager">
            <AppPagination compact :page="page" :page-size="pageSize" :total="report.tasks.length" @page="page = $event" />
          </div>
        </TabsContent>
      </Tabs>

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
