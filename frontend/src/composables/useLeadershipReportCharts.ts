import { productionTrendTheme } from '@/utils/reportChartTheme'
import { ref, type Ref } from 'vue'
import type { EChartsOption, BarSeriesOption, LineSeriesOption, YAXisComponentOption } from 'echarts'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use, type EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { useLeadershipReportData } from './useLeadershipReportData'
import type { LeadershipPeriodRecord, LeadershipReport } from '../types/reports'
import { useReportChartResize } from './useReportChartResize'
import { useReportChartTheme } from './useReportChartTheme'

export function useLeadershipReportCharts({
  report,
  monthlyReport,
  dailyChartRecords,
  monthlyRecords,
  pageActive,
  roundNumber,
  formatLength,
}: {
  report: Ref<LeadershipReport | null>
  monthlyReport: Ref<LeadershipReport | null>
  dailyChartRecords: ReturnType<typeof useLeadershipReportData>['dailyChartRecords']
  monthlyRecords: Ref<LeadershipPeriodRecord[]>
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

  function buildOption(monthly: boolean): EChartsOption {
    const { fontFamily } = theme.vars.value
    const { dark, grid, gridColor, axisColor, tooltip } = productionTrendTheme(theme.vars.value)
    const rows = monthly
      ? [...monthlyRecords.value].sort((a, b) => a.period_start.localeCompare(b.period_start))
      : dailyChartRecords.value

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
        splitNumber: 4,
        splitLine: { lineStyle: { color: gridColor } },
        axisLabel: {
          color: axisColor,
          fontSize: 12,
          formatter: (val: number) => (val >= 1000 ? `${+(val / 1000).toFixed(1)}k` : String(val)),
        },
      },
      {
        type: 'value',
        splitNumber: 4,
        minInterval: monthly ? 1 : 0,
        splitLine: { show: false },
        axisLabel: {
          color: axisColor,
          fontSize: 12,
          formatter: monthly ? '{value}' : '{value}h',
        },
      },
    ]

    const sky = dark ? '#38bdf8' : '#0ea5e9'
    const series: (BarSeriesOption | LineSeriesOption)[] = [
      {
        name: '切割长度',
        type: 'bar',
        barMaxWidth: 22,
        barGap: '20%',
        data: rows.map(row => roundNumber(row.cut_length_m)),
        tooltip: { valueFormatter: value => `${formatLength(value)} 米` },
        itemStyle: { color: tealGrad, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: '坡口长度',
        type: 'bar',
        barMaxWidth: 22,
        data: rows.map(row => roundNumber(row.groove_length_m)),
        tooltip: { valueFormatter: value => `${formatLength(value)} 米` },
        itemStyle: { color: amberGrad, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: monthly ? '完成任务' : '切割工时',
        type: 'line',
        smooth: 0.35,
        yAxisIndex: 1,
        symbol: 'circle',
        symbolSize: 6,
        connectNulls: !monthly,
        lineStyle: { width: 2, color: sky },
        itemStyle: { color: dark ? '#1c1c1f' : '#ffffff', borderColor: sky, borderWidth: 1.75 },
        data: monthly
          ? rows.map(row => row.task_count)
          : rows.map(row => row.work_time_seconds == null ? null : roundNumber(row.work_time_seconds / 3600)),
        tooltip: {
          valueFormatter: value => monthly
            ? (value == null ? '--' : `${value} 项`)
            : `${formatLength(value)} 小时`,
        },
      },
    ]

    return {
      animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      animationDuration: 280,
      animationDurationUpdate: 180,
      backgroundColor: 'transparent',
      textStyle: { fontFamily, color: axisColor },
      tooltip,
      grid,
      xAxis: {
        type: 'category',
        data: rows.map(row => (monthly ? row.period_start.slice(0, 7) : row.period_start.slice(5))),
        axisTick: { show: false },
        axisLine: { lineStyle: { color: gridColor } },
        axisLabel: { color: axisColor, fontSize: 12, margin: 10, hideOverlap: true },
      },
      yAxis,
      series,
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
