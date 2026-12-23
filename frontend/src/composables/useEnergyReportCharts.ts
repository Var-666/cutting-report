import { productionTrendTheme } from '@/utils/reportChartTheme'
import { ref, type Ref } from 'vue'
import type { EChartsOption, BarSeriesOption, YAXisComponentOption } from 'echarts'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use, type EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type { EnergyPeriodReport, EnergyTask, TaskEnergyReport } from '../types/energy'
import { useReportChartResize } from './useReportChartResize'
import { useReportChartTheme } from './useReportChartTheme'

export function useEnergyReportCharts({
  taskDay,
  monthlyReport,
  taskChartRows,
  summaryChartRows,
  units,
  format,
  pageActive,
}: {
  taskDay: Ref<TaskEnergyReport | null>
  monthlyReport: Ref<EnergyPeriodReport | null>
  taskChartRows: Ref<EnergyTask[]>
  summaryChartRows: Ref<EnergyPeriodReport['rows']>
  units: Ref<TaskEnergyReport['units']>
  format: (value: unknown, digits?: number) => string
  pageActive: Ref<boolean>
}) {
  use([BarChart, GridComponent, TooltipComponent, CanvasRenderer])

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
    const { fontFamily } = theme.vars.value
    const { dark, grid, gridColor, axisColor, tooltip } = productionTrendTheme(theme.vars.value)
    const tealGrad = makeGradient(
      dark ? 'rgba(94, 234, 212, 0.56)' : 'rgba(20, 184, 166, 0.54)',
      dark ? 'rgba(45, 212, 191, 0.16)' : 'rgba(13, 148, 136, 0.18)',
    )
    const amberGrad = makeGradient(
      dark ? 'rgba(251, 191, 36, 0.56)' : 'rgba(245, 158, 11, 0.56)',
      dark ? 'rgba(245, 158, 11, 0.16)' : 'rgba(217, 119, 6, 0.18)',
    )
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

    const series: BarSeriesOption[] = [
      {
        name: '电耗',
        type: 'bar',
        yAxisIndex: 0,
        barMaxWidth: 18,
        barGap: '20%',
        data: rows.map(row => chartValue(row.electricity)),
        tooltip: { valueFormatter: value => `${format(value)} ${elecUnit}` },
        itemStyle: { color: tealGrad, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: '气耗',
        type: 'bar',
        yAxisIndex: 1,
        barMaxWidth: 18,
        data: rows.map(row => chartValue(row.gas)),
        tooltip: { valueFormatter: value => `${format(value)} ${gasUnit}` },
        itemStyle: { color: amberGrad, borderRadius: [4, 4, 0, 0] },
      },
    ]

    return {
      textStyle: { fontFamily },
      tooltip,
      grid,
      xAxis: {
        type: 'category',
        data: rows.map(row => row.label),
        axisLine: { lineStyle: { color: gridColor } },
        axisTick: { show: false },
        axisLabel: { color: axisColor, fontSize: 12, hideOverlap: true, margin: 10 },
      },
      yAxis,
      series,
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
