<script setup lang="ts">
import { chartLabelSize } from '../theme/reportVariables'
import { reportAsyncError } from '../api/browserObservations.ts'

import type { PropType } from 'vue'
import type { EChartsOption } from 'echarts'
import type { EChartsType as ECharts } from 'echarts/core'
import type { DistributionItem, TopCutTask } from '../types/reports'

import { BarChart, PieChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { useReportChartTheme } from '../composables/useReportChartTheme.ts'

use([BarChart, PieChart, GridComponent, TooltipComponent, CanvasRenderer])

const props = defineProps({
  durationDistribution: { type: Array as PropType<DistributionItem[]>, default: () => [] },
  statusDistribution: { type: Array as PropType<DistributionItem[]>, default: () => [] },
  topCutLengthTasks: { type: Array as PropType<TopCutTask[]>, default: () => [] },
  loading: Boolean,
})

const chartTheme = useReportChartTheme(() => { disposeCharts(); renderCharts() })
const pageActive = ref(true)
const root = ref<HTMLElement | null>(null)
const durationElement = ref<HTMLElement | null>(null)
const topElement = ref<HTMLElement | null>(null)
const durationColors = computed(() => [chartTheme.colors.value.primary, chartTheme.vars.value.infoColor, chartTheme.colors.value.accent, chartTheme.colors.value.secondary, chartTheme.vars.value.textColor3])
const statusColors = computed<Record<string, string>>(() => ({ confirmed: chartTheme.colors.value.secondary, pending: chartTheme.colors.value.accent }))
const durationItems = computed(() => props.durationDistribution.filter((item) => Number(item.count) > 0))
const statusItems = computed(() => props.statusDistribution)
const topItems = computed(() => props.topCutLengthTasks.filter((item) => Number(item.cut_length_m) > 0).slice(0, 5))
const durationTotal = computed(() => durationItems.value.reduce((sum, item) => sum + Number(item.count), 0))
const statusTotal = computed(() => statusItems.value.reduce((sum, item) => sum + Number(item.count), 0))
const hasData = computed(() => durationTotal.value > 0 || statusTotal.value > 0 || topItems.value.length > 0)
let durationChart: ECharts | null = null
let topChart: ECharts | null = null
let resizeObserver: ResizeObserver | null = null

function percent(count: number, total: number) {
  return total ? `${(Number(count) / total * 100).toFixed(1)}%` : '0.0%'
}

function length(value: unknown) {
  return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
}

function disposeCharts() {
  durationChart?.dispose()
  topChart?.dispose()
  durationChart = null
  topChart = null
}

function renderCharts() {
  if (!pageActive.value) return
  if (!hasData.value) {
    disposeCharts()
    return
  }
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (durationElement.value && durationItems.value.length) {
    if (!durationChart || durationChart.getDom() !== durationElement.value) {
      durationChart?.dispose()
      durationChart = init(durationElement.value, chartTheme.darkMode.value ? 'dark' : undefined)
    }
    durationChart.setOption<EChartsOption>({
      animation: !reducedMotion,
      backgroundColor: 'transparent',
      textStyle: { fontFamily: chartTheme.vars.value.fontFamily },
      color: durationColors.value,
      tooltip: {
        trigger: 'item',
        formatter: (params) => { const { name, value, percent: ratio } = Array.isArray(params) ? params[0] : params; return `${name}<br>${value} 项（${ratio}%）` },
      },
      series: [{
        name: '任务时长',
        type: 'pie',
        radius: ['58%', '82%'],
        center: ['50%', '50%'],
        avoidLabelOverlap: true,
        label: { show: false },
        emphasis: { scaleSize: 5 },
        itemStyle: { borderColor: chartTheme.vars.value.cardColor, borderWidth: 2 },
        data: durationItems.value.map((item) => ({ name: item.label, value: Number(item.count) })),
      }],
    }, true)
  }
  if (topElement.value && topItems.value.length) {
    if (!topChart || topChart.getDom() !== topElement.value) {
      topChart?.dispose()
      topChart = init(topElement.value, chartTheme.darkMode.value ? 'dark' : undefined)
    }
    topChart.setOption<EChartsOption>({
      animation: !reducedMotion,
      backgroundColor: 'transparent',
      textStyle: { fontFamily: chartTheme.vars.value.fontFamily },
      tooltip: {
        renderMode: 'richText',
        trigger: 'item',
        formatter: (params) => {
          const { dataIndex } = Array.isArray(params) ? params[0] : params
          const item = topItems.value[dataIndex]
          return `${item.program_no || item.task_id}\n任务 ${item.task_id}\n切割长度 ${length(item.cut_length_m)} 米`
        },
      },
      grid: { left: 110, right: 60, top: 14, bottom: 24 },
      xAxis: {
        type: 'value',
        splitNumber: 3,
        axisLabel: { color: chartTheme.vars.value.textColor3, fontSize: chartLabelSize, hideOverlap: true },
        splitLine: { lineStyle: { color: chartTheme.vars.value.dividerColor } },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: topItems.value.map((item, index) => `${index + 1}. ${item.program_no || item.task_id}`),
        axisTick: { show: false },
        axisLine: { show: false },
        axisLabel: { color: chartTheme.vars.value.textColor3, fontSize: chartLabelSize, width: 96, overflow: 'truncate' },
      },
      series: [{
        name: '切割长度',
        type: 'bar',
        barMaxWidth: 18,
        data: topItems.value.map((item) => Number(item.cut_length_m)),
        itemStyle: { color: chartTheme.vars.value.primaryColor, borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: 'right', color: chartTheme.vars.value.textColor1, fontSize: chartLabelSize, formatter: ({ value }) => length(value) },
      }],
    }, true)
  }
}

async function refreshCharts() {
  await nextTick()
  renderCharts()
  durationChart?.resize()
  topChart?.resize()
}

watch(
  () => [props.durationDistribution, props.statusDistribution, props.topCutLengthTasks, props.loading],
  refreshCharts,
  { deep: true },
)

onMounted(() => {
  resizeObserver = new ResizeObserver(() => {
    durationChart?.resize()
    topChart?.resize()
  })
  if (root.value) resizeObserver.observe(root.value)
  refreshCharts().catch(reportAsyncError)
})
onActivated(() => { pageActive.value = true; refreshCharts().catch(reportAsyncError) })
onDeactivated(() => { pageActive.value = false })
onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  disposeCharts()
})
</script>

<template>
  <section ref="root" class="workshop-structure" aria-labelledby="workshop-structure-title">
    <header class="workshop-structure__head">
      <div><span><AppIcon name="chart" :size="17" tone="current" /></span><h2 id="workshop-structure-title">任务结构概览</h2></div>
    </header>
    <div v-if="loading && !hasData" class="workshop-structure__state" role="status">正在统计任务结构…</div>
    <div v-else-if="!hasData" class="workshop-structure__state">当前筛选范围暂无可统计任务</div>
    <div v-else class="workshop-structure__grid">
      <article>
        <header><div><AppIcon name="clock" :size="17" tone="current" /><h3>任务时长分布</h3></div><span>{{ durationTotal }} 项</span></header>
        <div class="duration-visual">
          <div class="duration-donut">
            <div ref="durationElement" class="duration-chart" role="img" :aria-label="`任务时长分布，共 ${durationTotal} 项任务`"></div>
            <p><strong>{{ durationTotal }}</strong><span>总任务数</span></p>
          </div>
          <ul aria-label="任务时长分布明细">
            <li v-for="(item, index) in durationItems" :key="item.key"><i :style="{ background: durationColors[index] }"></i><span>{{ item.label }}</span><strong>{{ item.count }}</strong><small>{{ percent(item.count, durationTotal) }}</small></li>
          </ul>
        </div>
      </article>
      <article>
        <header><div><AppIcon name="activity" :size="17" tone="current" /><h3>任务确认状态</h3></div><span>{{ statusTotal }} 项</span></header>
        <div v-if="statusTotal" class="status-visual">
          <div class="status-progress" role="img" :aria-label="`任务确认状态：${statusItems.map((item) => `${item.label} ${item.count} 项`).join('，')}`">
            <span v-for="item in statusItems" :key="item.key" :style="{ width: percent(item.count, statusTotal), background: statusColors[item.key] || chartTheme.vars.value.primaryColor }"></span>
          </div>
          <ul aria-label="任务确认状态明细">
            <li v-for="item in statusItems" :key="item.key"><i :style="{ background: statusColors[item.key] || chartTheme.vars.value.primaryColor }"></i><span>{{ item.label }}</span><strong>{{ item.count }} 项</strong><small>{{ percent(item.count, statusTotal) }}</small></li>
          </ul>
        </div>
        <div v-else class="chart-empty">暂无确认状态数据</div>
      </article>
      <article>
        <header><div><AppIcon name="ruler" :size="17" tone="current" /><h3>切割长度前五名</h3></div><span>单位：米</span></header>
        <div v-if="topItems.length" ref="topElement" class="top-chart" role="img" :aria-label="`切割长度前五名：${topItems.map((item) => `${item.program_no || item.task_id} ${length(item.cut_length_m)} 米`).join('，')}`"></div>
        <div v-else class="chart-empty">当前任务暂无有效切割长度</div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.workshop-structure{--structure-chart-height:190px;--structure-inset:13px;overflow:hidden;margin:0 0 var(--gap-content);border:var(--border-width) solid var(--theme-border-color);border-radius:var(--report-panel-radius);background:rgb(var(--container-bg-color));box-shadow:var(--theme-shadow)}
.workshop-structure__head{min-height:47px;display:flex;align-items:center;justify-content:space-between;gap:var(--space-4);padding:0 var(--inset-compact);border-bottom:var(--border-width) solid var(--theme-border-color);background:var(--panel-heading-bg)}.workshop-structure__head>div,.workshop-structure article header>div{display:flex;align-items:center;gap:var(--space-2)}.workshop-structure__head>div>span{width:var(--panel-icon-width);height:var(--panel-icon-height);display:grid;place-items:center;color:rgb(var(--info-color));border-radius:var(--radius-compact);background:rgb(var(--info-color) / .1)}.workshop-structure__head h2{margin:0;color:var(--text-color-1);font-size:var(--font-emphasis)}.workshop-structure__head p{margin:0;color:var(--text-color-3);font-size:var(--font-auxiliary)}
.workshop-structure__grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:var(--gap-content);padding:11px var(--structure-inset) var(--structure-inset)}.workshop-structure article{min-width:0;overflow:hidden;border:var(--border-width) solid var(--theme-border-color);border-radius:var(--card-radius);background:rgb(var(--container-bg-color))}.workshop-structure article header{min-height:42px;display:flex;align-items:center;justify-content:space-between;gap:var(--space-3);padding:0 var(--structure-inset);border-bottom:var(--border-width) solid var(--theme-border-color);background:rgb(var(--container-bg-color))}.workshop-structure article h3{margin:0;color:var(--text-color-1);font-size:var(--font-auxiliary)}.workshop-structure article header .app-icon{color:rgb(var(--info-color))}.workshop-structure article header>span{color:var(--muted);font-size:var(--font-auxiliary)}
.duration-visual{min-height:var(--structure-chart-height);display:grid;grid-template-columns:minmax(125px,.8fr) minmax(0,1fr);align-items:center;gap:var(--gap-compact);padding:var(--gap-compact) var(--gap-content) var(--gap-content)}.duration-donut{position:relative;min-width:0;height:174px}.duration-chart{width:100%;height:100%}.duration-donut>p{position:absolute;inset:50% auto auto 50%;display:flex;align-items:center;flex-direction:column;margin:0;pointer-events:none;transform:translate(-50%,-50%)}.duration-donut strong{color:var(--text-color-1);font-size:var(--font-kpi-value);line-height:1}.duration-donut span{margin-top:5px;color:var(--muted);font-size:var(--font-auxiliary)}.duration-visual ul{display:grid;gap:9px;min-width:0;margin:0;padding:0;list-style:none}.duration-visual li{display:grid;grid-template-columns:var(--legend-dot-size) minmax(0,1fr) 20px 35px;align-items:center;gap:var(--gap-icon);color:var(--text-color-3);font-size:var(--font-auxiliary)}.duration-visual li i{width:var(--legend-dot-size);height:var(--legend-dot-size);border-radius:50%}.duration-visual li span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.duration-visual li strong{color:var(--text-color-1);text-align:right;font-size:var(--font-auxiliary)}.duration-visual li small{color:var(--text-color-3);text-align:right;font-size:var(--font-auxiliary)}.status-visual{min-height:var(--structure-chart-height);display:flex;flex-direction:column;justify-content:center;gap:var(--panel-stack-gap);padding:var(--panel-stack-gap) var(--inset-roomy)}.status-progress{height:26px;display:flex;overflow:hidden;border-radius:var(--radius-compact);background:rgb(var(--info-color) / .1)}.status-progress span{height:100%}.status-visual ul{display:grid;gap:var(--space-3);margin:0;padding:0;list-style:none}.status-visual li{display:grid;grid-template-columns:var(--legend-dot-large) minmax(0,1fr) auto 47px;align-items:center;gap:var(--space-2);color:var(--text-color-3);font-size:var(--font-auxiliary)}.status-visual li i{width:var(--legend-dot-large);height:var(--legend-dot-large);border-radius:50%}.status-visual li strong{color:var(--text-color-1);font-size:var(--font-auxiliary)}.status-visual li small{text-align:right;color:var(--muted);font-size:var(--font-auxiliary)}.top-chart{width:100%;height:var(--structure-chart-height)}.chart-empty{min-height:var(--structure-chart-height);display:grid;place-items:center;padding:var(--space-5);color:var(--muted);font-size:var(--font-auxiliary);text-align:center}.workshop-structure__state{min-height:150px;display:grid;place-items:center;color:var(--muted);font-size:var(--font-auxiliary)}
@media(max-width:1100px){.workshop-structure__grid{grid-template-columns:repeat(2,minmax(0,1fr))}.workshop-structure article:last-child{grid-column:1/-1}.top-chart{max-width:650px;margin:0 auto}}
@media(max-width:760px){.workshop-structure__grid{grid-template-columns:1fr}.workshop-structure article:last-child{grid-column:auto}}
@media(max-width:560px){.workshop-structure__head{align-items:flex-start;flex-direction:column;padding:var(--gap-content) var(--space-3)}.duration-visual{grid-template-columns:1fr}.duration-donut{height:160px}.duration-visual ul{padding:0 var(--space-2) var(--gap-compact)}}
</style>
