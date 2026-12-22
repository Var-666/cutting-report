import { ref, type Ref } from 'vue'
import type { EChartsOption, LineSeriesOption, YAXisComponentOption } from 'echarts'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use, type EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { useLeadershipReportData } from './useLeadershipReportData'
import type { LeadershipPeriodRecord, LeadershipReport } from '../types/reports'
import { useReportChartResize } from './useReportChartResize'
import { useReportChartTheme } from './useReportChartTheme'

type TrendSeries = Omit<LineSeriesOption, 'type'> & {
  name: string
  type: 'bar' | 'line'
  barMaxWidth?: number
  barGap?: string
}

export function useLeadershipReportCharts({
  report,
  monthlyReport,
  dailyChartRecords,
  monthlyRecords,
  chartType,
  pageActive,
  roundNumber,
  formatLength,
}: {
  report: Ref<LeadershipReport | null>
  monthlyReport: Ref<LeadershipReport | null>
  dailyChartRecords: ReturnType<typeof useLeadershipReportData>['dailyChartRecords']
  monthlyRecords: Ref<LeadershipPeriodRecord[]>
  chartType: Ref<string>
  pageActive: Ref<boolean>
  roundNumber: (value: unknown, digits?: number) => number | null
  formatLength: (value: unknown) => string
}) {
  use([BarChart, LineChart, GridComponent, TooltipComponent, CanvasRenderer])

  const dailyChartEl = ref<HTMLElement | null>(null)
  const monthlyChartEl = ref<HTMLElement | null>(null)
  let dailyChart: EChartsType | null = null
  let monthlyChart: EChartsType | null = null

  const theme = useReportChartTheme(() => {
    disposeCharts()
    renderCharts()
  })

  const resize = useReportChartResize(
    () => [dailyChartEl.value, monthlyChartEl.value],
    () => (pageActive.value ? [dailyChart, monthlyChart] : []),
  )

  function makeBarGradient(topColor: string, bottomColor: string) {
    return new graphic.LinearGradient(0, 0, 0, 1, [
      { offset: 0, color: topColor },
      { offset: 1, color: bottomColor },
    ])
  }

  function applyChartType(series: TrendSeries, dark: boolean): TrendSeries {
    if (chartType.value === 'bar_line' && series.type === 'line') return series
    if (chartType.value === 'bar' || chartType.value === 'bar_line') {
      const { smooth, lineStyle, symbol, symbolSize, areaStyle, ...bar } = series
      const isSky = series.name === '完成任务' || series.name === '切割工时'
      return {
        ...bar,
        type: 'bar',
        barMaxWidth: isSky ? 16 : 22,
        itemStyle: {
          ...bar.itemStyle,
          color: isSky
            ? (dark ? 'rgba(56, 189, 248, 0.55)' : 'rgba(14, 165, 233, 0.52)')
            : bar.itemStyle?.color,
          borderRadius: [4, 4, 0, 0],
        },
      }
    }
    const solidColor = series.name === '切割长度'
      ? (dark ? '#2dd4bf' : '#0d9488')
      : series.name === '坡口长度'
        ? (dark ? '#f59e0b' : '#d97706')
        : (dark ? '#38bdf8' : '#0ea5e9')
    const areaFill = series.name === '切割长度'
      ? makeBarGradient(dark ? 'rgba(45, 212, 191, 0.24)' : 'rgba(13, 148, 136, 0.18)', 'rgba(13, 148, 136, 0)')
      : series.name === '坡口长度'
        ? makeBarGradient(dark ? 'rgba(245, 158, 11, 0.22)' : 'rgba(217, 119, 6, 0.16)', 'rgba(217, 119, 6, 0)')
        : makeBarGradient(dark ? 'rgba(56, 189, 248, 0.18)' : 'rgba(14, 165, 233, 0.14)', 'rgba(14, 165, 233, 0)')
    const cardBg = dark ? '#1c1c1f' : '#ffffff'
    const line: TrendSeries = {
      ...series,
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 6,
      lineStyle: { width: series.name === '坡口长度' ? 1.8 : 2, color: solidColor },
      itemStyle: { color: cardBg, borderColor: solidColor, borderWidth: 1.75 },
    }
    if (chartType.value === 'area') line.areaStyle = { color: areaFill }
    return line
  }

  function buildOption(monthly: boolean): EChartsOption {
    const dark = theme.darkMode.value
    const { fontFamily, popoverColor, borderColor, textColor1 } = theme.vars.value
    const rows = monthly
      ? [...monthlyRecords.value].sort((a, b) => a.period_start.localeCompare(b.period_start))
      : dailyChartRecords.value

    const gridColor = dark ? 'rgba(255, 255, 255, 0.07)' : 'rgba(15, 23, 42, 0.065)'
    const axisColor = dark ? '#9ca3af' : '#525866'
    const sky = dark ? '#38bdf8' : '#0ea5e9'
    const cardBg = dark ? '#1c1c1f' : '#ffffff'

    const tealGrad = makeBarGradient(
      dark ? 'rgba(94, 234, 212, 0.56)' : 'rgba(20, 184, 166, 0.54)',
      dark ? 'rgba(45, 212, 191, 0.16)' : 'rgba(13, 148, 136, 0.18)',
    )
    const amberGrad = makeBarGradient(
      dark ? 'rgba(251, 191, 36, 0.56)' : 'rgba(245, 158, 11, 0.56)',
      dark ? 'rgba(245, 158, 11, 0.16)' : 'rgba(217, 119, 6, 0.18)',
    )

    const yAxis: YAXisComponentOption[] = [
      {
        type: 'value',
        splitNumber: 3,
        splitLine: { lineStyle: { color: gridColor } },
        axisLabel: {
          color: axisColor,
          fontSize: 12,
          formatter: (val: number) => (val >= 1000 ? `${+(val / 1000).toFixed(1)}k` : String(val)),
        },
      },
      {
        type: 'value',
        splitNumber: 3,
        splitLine: { show: false },
        axisLabel: {
          color: axisColor,
          fontSize: 12,
          formatter: (val: number) => (monthly ? String(Math.round(val)) : `${Math.round(val)}h`),
        },
      },
    ]

    const baseSeries: TrendSeries[] = [
      {
        name: '切割长度',
        type: 'bar',
        barGap: '14%',
        data: rows.map(row => roundNumber(row.cut_length_m)),
        tooltip: { valueFormatter: value => `${formatLength(value)} 米` },
        itemStyle: { color: tealGrad, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: '坡口长度',
        type: 'bar',
        data: rows.map(row => roundNumber(row.groove_length_m)),
        tooltip: { valueFormatter: value => `${formatLength(value)} 米` },
        itemStyle: { color: amberGrad, borderRadius: [4, 4, 0, 0] },
      },
      monthly
        ? {
            name: '完成任务',
            type: 'line',
            yAxisIndex: 1,
            smooth: true,
            symbol: 'circle',
            symbolSize: 6,
            lineStyle: { width: 2, color: sky },
            itemStyle: { color: cardBg, borderColor: sky, borderWidth: 1.75 },
            data: rows.map(row => row.task_count),
            tooltip: { valueFormatter: value => (value == null ? '--' : `${value} 项`) },
          }
        : {
            name: '切割工时',
            type: 'line',
            yAxisIndex: 1,
            smooth: true,
            symbol: 'circle',
            symbolSize: 6,
            lineStyle: { width: 2, color: sky },
            itemStyle: { color: cardBg, borderColor: sky, borderWidth: 1.75 },
            data: rows.map(({ work_time_seconds }) => (work_time_seconds == null ? null : roundNumber(work_time_seconds / 3600))),
            tooltip: { valueFormatter: value => `${formatLength(value)} 小时` },
          },
    ]

    return {
      animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      animationDuration: 280,
      animationDurationUpdate: 180,
      backgroundColor: 'transparent',
      textStyle: { fontFamily, color: axisColor },
      tooltip: {
        trigger: 'axis',
        confine: true,
        backgroundColor: popoverColor,
        borderColor,
        textStyle: { color: textColor1, fontSize: 12 },
        axisPointer: {
          type: 'line',
          lineStyle: { color: dark ? 'rgba(255,255,255,0.20)' : 'rgba(15,23,42,0.16)', type: 'dashed' },
        },
      },
      grid: { left: 48, right: 44, top: 18, bottom: 26 },
      xAxis: {
        type: 'category',
        data: rows.map(row => (monthly ? row.period_start.slice(0, 7) : row.period_start.slice(5))),
        axisTick: { show: false },
        axisLine: { lineStyle: { color: gridColor } },
        axisLabel: { color: axisColor, fontSize: 12, margin: 10, hideOverlap: true },
      },
      yAxis,
      series: baseSeries.map(item => applyChartType(item, dark)),
    }
  }

  function draw(chart: EChartsType | null, element: HTMLElement, monthly: boolean) {
    chart ||= init(element, theme.darkMode.value ? 'dark' : undefined)
    chart.setOption<EChartsOption>(buildOption(monthly), true)
    return chart
  }

  function renderCharts({ primary = true, monthly = true } = {}) {
    if (!pageActive.value) return
    if (primary && dailyChartEl.value && report.value && dailyChartRecords.value.length) {
      dailyChart = draw(dailyChart, dailyChartEl.value, false)
    } else if (primary && (!report.value || !dailyChartRecords.value.length) && dailyChart) {
      dailyChart.dispose()
      dailyChart = null
    }
    if (monthly && monthlyChartEl.value && monthlyReport.value && monthlyRecords.value.length) {
      monthlyChart = draw(monthlyChart, monthlyChartEl.value, true)
    } else if (monthly && (!monthlyReport.value || !monthlyRecords.value.length) && monthlyChart) {
      monthlyChart.dispose()
      monthlyChart = null
    }
  }

  function disposeCharts() {
    dailyChart?.dispose()
    monthlyChart?.dispose()
    dailyChart = null
    monthlyChart = null
  }

  function chartsMissing() {
    return Boolean(
      (dailyChartEl.value && dailyChartRecords.value.length && !dailyChart)
      || (monthlyChartEl.value && monthlyRecords.value.length && !monthlyChart),
    )
  }

  return {
    dailyChartEl,
    monthlyChartEl,
    renderCharts,
    disposeCharts,
    chartsMissing,
    ...resize,
  }
}
