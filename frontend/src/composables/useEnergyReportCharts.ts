import { ref, type Ref } from 'vue'
import type { EChartsOption, LineSeriesOption, YAXisComponentOption } from 'echarts'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use, type EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { EnergyPeriodReport, EnergyTask, TaskEnergyReport } from '../types/energy'
import { useReportChartResize } from './useReportChartResize'
import { useReportChartTheme } from './useReportChartTheme'

type EnergySeries = Omit<LineSeriesOption, 'type'> & {
  name: string
  type: 'bar' | 'line'
  barMaxWidth?: number
  barGap?: string
}

export function useEnergyReportCharts({
  taskDay,
  monthlyReport,
  taskChartRows,
  summaryChartRows,
  units,
  format,
  chartType,
  pageActive,
}: {
  taskDay: Ref<TaskEnergyReport | null>
  monthlyReport: Ref<EnergyPeriodReport | null>
  taskChartRows: Ref<EnergyTask[]>
  summaryChartRows: Ref<EnergyPeriodReport['rows']>
  units: Ref<TaskEnergyReport['units']>
  format: (value: unknown, digits?: number) => string
  chartType: Ref<string>
  pageActive: Ref<boolean>
}) {
  use([BarChart, LineChart, GridComponent, TooltipComponent, CanvasRenderer])

  const taskChartEl = ref<HTMLElement | null>(null)
  const monthlyChartEl = ref<HTMLElement | null>(null)
  let taskChart: EChartsType | null = null
  let monthlyChart: EChartsType | null = null

  const theme = useReportChartTheme(() => {
    disposeCharts()
    renderCharts()
  })

  const resize = useReportChartResize(
    () => [taskChartEl.value, monthlyChartEl.value],
    () => (pageActive.value ? [taskChart, monthlyChart] : []),
  )

  function chartValue(value: unknown) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return null
    return Number(Number(value).toFixed(1))
  }

  function makeGradient(topColor: string, bottomColor: string) {
    return new graphic.LinearGradient(0, 0, 0, 1, [
      { offset: 0, color: topColor },
      { offset: 1, color: bottomColor },
    ])
  }

  function formatMonthLabel(raw: string) {
    const match = raw.match(/^(\d{4})-(\d{2})/)
    return match ? `${match[2]}月` : raw
  }

  function buildOption(monthly: boolean): EChartsOption {
    const dark = theme.darkMode.value
    const { fontFamily, popoverColor, borderColor, textColor1 } = theme.vars.value
    const gridColor = dark ? 'rgba(255, 255, 255, 0.07)' : 'rgba(15, 23, 42, 0.065)'
    const axisColor = dark ? '#9ca3af' : '#525866'
    const cardBg = dark ? '#1c1c1f' : '#ffffff'
    const teal = dark ? '#2dd4bf' : '#0d9488'
    const amber = dark ? '#f59e0b' : '#d97706'

    const tealGrad = makeGradient(
      dark ? 'rgba(94, 234, 212, 0.56)' : 'rgba(20, 184, 166, 0.54)',
      dark ? 'rgba(45, 212, 191, 0.16)' : 'rgba(13, 148, 136, 0.18)',
    )
    const amberGrad = makeGradient(
      dark ? 'rgba(251, 191, 36, 0.56)' : 'rgba(245, 158, 11, 0.56)',
      dark ? 'rgba(245, 158, 11, 0.16)' : 'rgba(217, 119, 6, 0.18)',
    )
    const tealArea = makeGradient(dark ? 'rgba(45, 212, 191, 0.24)' : 'rgba(13, 148, 136, 0.18)', 'rgba(13, 148, 136, 0)')
    const amberArea = makeGradient(dark ? 'rgba(245, 158, 11, 0.22)' : 'rgba(217, 119, 6, 0.16)', 'rgba(217, 119, 6, 0)')

    const rows = monthly
      ? summaryChartRows.value.map(row => ({
          label: formatMonthLabel(row.report_date),
          electricity: row.electricity.value,
          gas: row.gas.value,
        }))
      : taskChartRows.value.map(row => ({
          label: String(row.production_time || '').slice(5, 16).replace('T', ' ') || row.segment_name || '—',
          electricity: row.electricity_consumption,
          gas: row.gas_consumption,
        }))

    const elecUnit = units.value.electricity
    const gasUnit = units.value.gas
    const mode = chartType.value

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
        splitLine: { show: false },
        axisLabel: {
          color: axisColor,
          fontSize: 12,
          formatter: (val: number) => (val >= 1000 ? `${+(val / 1000).toFixed(1)}k` : String(val)),
        },
      },
    ]

    const elecSeries: EnergySeries = mode === 'line' || mode === 'area'
      ? {
          name: '电耗',
          type: 'line',
          yAxisIndex: 0,
          smooth: true,
          symbol: 'circle',
          symbolSize: 6,
          data: rows.map(row => chartValue(row.electricity)),
          tooltip: { valueFormatter: value => `${format(value)} ${elecUnit}` },
          lineStyle: { width: 2, color: teal },
          itemStyle: { color: cardBg, borderColor: teal, borderWidth: 1.75 },
          ...(mode === 'area' ? { areaStyle: { color: tealArea } } : {}),
        }
      : {
          name: '电耗',
          type: 'bar',
          yAxisIndex: 0,
          barMaxWidth: mode === 'bar' ? 18 : 22,
          barGap: '14%',
          data: rows.map(row => chartValue(row.electricity)),
          tooltip: { valueFormatter: value => `${format(value)} ${elecUnit}` },
          itemStyle: { color: tealGrad, borderRadius: [4, 4, 0, 0] },
        }

    const gasSeries: EnergySeries = mode === 'bar'
      ? {
          name: '气耗',
          type: 'bar',
          yAxisIndex: 1,
          barMaxWidth: 18,
          data: rows.map(row => chartValue(row.gas)),
          tooltip: { valueFormatter: value => `${format(value)} ${gasUnit}` },
          itemStyle: { color: amberGrad, borderRadius: [4, 4, 0, 0] },
        }
      : {
          name: '气耗',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          symbol: 'circle',
          symbolSize: 6,
          data: rows.map(row => chartValue(row.gas)),
          tooltip: { valueFormatter: value => `${format(value)} ${gasUnit}` },
          lineStyle: { width: 2, color: amber },
          itemStyle: { color: cardBg, borderColor: amber, borderWidth: 1.75 },
          ...(mode === 'area' ? { areaStyle: { color: amberArea } } : {}),
        }

    return {
      textStyle: { fontFamily },
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: mode === 'line' || mode === 'area' ? 'line' : 'shadow',
          shadowStyle: { color: dark ? 'rgba(255,255,255,0.04)' : 'rgba(15,23,42,0.035)' },
          lineStyle: { color: dark ? 'rgba(255,255,255,0.18)' : 'rgba(15,23,42,0.16)', type: 'dashed' },
        },
        backgroundColor: popoverColor,
        borderColor,
        borderWidth: 1,
        textStyle: { color: textColor1, fontSize: 12 },
      },
      grid: { left: 48, right: 44, top: 20, bottom: 28, containLabel: false },
      xAxis: {
        type: 'category',
        data: rows.map(row => row.label),
        axisLine: { lineStyle: { color: dark ? 'rgba(255,255,255,0.10)' : 'rgba(15,23,42,0.10)' } },
        axisTick: { show: false },
        axisLabel: { color: axisColor, fontSize: 12, hideOverlap: true, margin: 10 },
      },
      yAxis,
      series: [elecSeries, gasSeries],
    }
  }

  function renderChart(el: HTMLElement | null, current: EChartsType | null, monthly: boolean, hasData: boolean) {
    if (!el || !hasData) {
      current?.dispose()
      return null
    }
    const instance = current && current.getDom() === el ? current : (current?.dispose(), init(el, undefined, { renderer: 'canvas' }))
    instance.setOption(buildOption(monthly), { notMerge: true })
    instance.resize()
    return instance
  }

  function renderCharts({ task = true, summary = true } = {}) {
    if (!pageActive.value) return
    if (task) {
      taskChart = renderChart(taskChartEl.value, taskChart, false, Boolean(taskDay.value && taskChartRows.value.length))
    }
    if (summary) {
      monthlyChart = renderChart(monthlyChartEl.value, monthlyChart, true, Boolean(monthlyReport.value && summaryChartRows.value.length))
    }
    resize.stopResizeListening()
    resize.startResizeListening()
  }

  function disposeCharts() {
    taskChart?.dispose()
    monthlyChart?.dispose()
    taskChart = null
    monthlyChart = null
  }

  function chartsMissing() {
    return Boolean((taskChartEl.value && taskChartRows.value.length && !taskChart)
      || (monthlyChartEl.value && summaryChartRows.value.length && !monthlyChart))
  }

  return {
    taskChartEl,
    monthlyChartEl,
    renderCharts,
    disposeCharts,
    startResizeListening: resize.startResizeListening,
    stopResizeListening: resize.stopResizeListening,
    chartsMissing,
  }
}
