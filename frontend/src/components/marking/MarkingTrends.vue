<script setup lang="ts">
import { productionTrendTheme } from '@/utils/reportChartTheme'
import { computed } from 'vue'
import type { EChartsOption, SeriesOption } from 'echarts'
import ReportChart from '@/components/reports/AsyncReportChart'
import { useChartPalette } from '@/theme/reportVariables'
import type { MarkingReport } from './report'

const props = defineProps<{ report: MarkingReport; monthly?: boolean }>()
const palette = useChartPalette()
type Series = { label: string; values: (number | null)[]; tone: 'teal' | 'sky' | 'amber' }

function chart(title: string, period: string, ticks: string[], lines: Series[]) {
  const theme = palette.value
  const { grid, axisColor, gridColor, tooltip } = productionTrendTheme(theme)
  const colors = { teal: theme.lengthColor, sky: theme.infoColor, amber: theme.warningColor }
  const series: SeriesOption[] = lines.map(({ label, values, tone }, i) => {
    const color = colors[tone]
    const base = { name: label, data: values, yAxisIndex: props.monthly ? i : 0 }
    if (tone === 'amber') return { ...base, type: 'line', symbol: 'circle', symbolSize: 7, itemStyle: { color } }
    return {
      ...base, type: 'bar', barMaxWidth: props.monthly ? 38 : lines.length > 1 ? 16 : 25, barGap: '16%',
      label: {
        show: ticks.length <= 17 && (props.monthly || lines.length === 1), position: 'top', fontSize: 11,
        color: theme.textColor3, formatter: p => typeof p.value === 'number' && p.value > 0 ? p.value.toFixed(props.monthly ? 2 : 1) : '',
      },
      itemStyle: {
        borderRadius: [4, 4, 0, 0],
        color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: color + 'cd' }, { offset: 1, color: color + '30' }] },
      },
    }
  })
  const option: EChartsOption = {
    grid: { ...grid, left: props.monthly ? 64 : grid.left, right: props.monthly ? 55 : 16 },
    tooltip: { ...tooltip, valueFormatter: v => typeof v === 'number' ? v.toFixed(2) : '—' },
    xAxis: { type: 'category', data: ticks, axisLabel: { color: axisColor, fontSize: 12, hideOverlap: true },
      axisTick: { show: false }, axisLine: { lineStyle: { color: gridColor } } },
    yAxis: (props.monthly ? lines : lines.slice(0, 1)).map(({ tone }, i) => ({
      type: 'value', splitNumber: 4, min: 0, max: tone === 'amber' ? 100 : lines.length === 1 && tone === 'sky' ? 60 : undefined,
      axisLabel: { color: axisColor, fontSize: 12, formatter: tone === 'amber' ? '{value}%' : '{value}' },
      splitLine: { show: !i, lineStyle: { color: gridColor } },
    })),
    series,
  }
  return { title, period, lines, option, populated: lines.some(l => l.values.some(v => v !== null)) }
}

const charts = computed(() => {
  const { months, days, hours, fullDetail } = props.report
  if (props.monthly) return [
    chart('近 12 个月生产统计', months[0].month + ' 至 ' + months[11].month, months.map(m => m.month.slice(5) + '月'), [
      { label: '划线长度（m）', values: months.map(m => m.reading?.length ?? null), tone: 'teal' },
      { label: '厂家稼动率（%）', values: months.map(m => m.reading?.utilization ?? null), tone: 'amber' },
    ]),
  ]
  const ticks = fullDetail ? hours.map(h => h.tick) : days.map(d => d.date.slice(5))
  return fullDetail ? [
    chart('生产趋势', '按完工小时', ticks, [
      { label: '划线长度（m）', values: hours.map(h => h.length), tone: 'teal' },
      { label: '空走长度（m）', values: hours.map(h => h.travel), tone: 'sky' },
    ]),
    chart('加工时间趋势', '按小时', ticks, [{ label: '加工时间（分）', values: hours.map(h => h.minutes), tone: 'sky' }]),
  ] : [
    chart('生产趋势', '按天', ticks, [{ label: '划线长度（m）', values: days.map(d => d.reading?.length ?? null), tone: 'teal' }]),
    chart('设备稼动率趋势', '按天', ticks, [{ label: '厂家稼动率（%）', values: days.map(d => d.reading?.utilization ?? null), tone: 'amber' }]),
  ]
})
</script>

<template>
  <article v-for="item in charts" :key="item.title" :class="monthly ? 'monthly' : 'pc-card'">
    <header class="pc-card-hd">
      <div class="pc-hd-title">
        <h2 v-if="!monthly">{{ item.title }}</h2>
        <span class="pc-hd-meta">{{ item.period }}</span>
      </div>
      <div class="legend">
        <span v-for="line in item.lines" :key="line.label"><i class="lr-th-dot" :class="line.tone" />{{ line.label }}</span>
      </div>
    </header>
    <div class="plot">
      <ReportChart v-if="item.populated" :option="item.option" :label="item.title" />
      <span v-else>所选区间暂无样本</span>
    </div>
  </article>
</template>

<style scoped src="../../assets/production-output.css"></style>
<style scoped>
.legend { display: flex; gap: 12px; color: var(--pp-fg-3); font-size: 12px; }
.plot { height: var(--trend-height); display: grid; place-items: center; padding: var(--trend-padding); color: var(--pp-fg-3); }
.pc-card .pc-card-hd { padding-block: 9px; }
.pc-card .plot { height: clamp(160px, 14cqi, 235px); padding-block: 5px 2px; }
.plot :deep(.report-chart) { min-height: 0; }
.monthly { border-bottom: 1px solid var(--pp-border); }
.monthly .pc-card-hd { border: 0; padding-bottom: 0; }
</style>
