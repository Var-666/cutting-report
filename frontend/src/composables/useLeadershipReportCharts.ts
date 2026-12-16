import type { Ref } from 'vue'
import type { useLeadershipReportData } from './useLeadershipReportData'
import type { LeadershipPeriodRecord, LeadershipReport } from '../types/reports'
import type { BarSeriesOption, LineSeriesOption, EChartsOption } from 'echarts'
import type { EChartsType as ECharts } from 'echarts/core'
import { ref } from 'vue'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import ReportTrendPanel from '../components/ReportTrendPanel.vue'
import { createReportChartGrid } from '../utils/reportChartTheme'
import { useReportChartResize } from './useReportChartResize'
import { useReportChartTheme } from './useReportChartTheme'

export function useLeadershipReportCharts({ report, monthlyReport, dailyChartRecords, monthlyRecords, chartType, pageActive, roundNumber, formatLength }: {
  report: Ref<LeadershipReport | null>
  monthlyReport: Ref<LeadershipReport | null>
  dailyChartRecords: ReturnType<typeof useLeadershipReportData>['dailyChartRecords']
  monthlyRecords: Ref<LeadershipPeriodRecord[]>
  chartType: Ref<string>
  pageActive: Ref<boolean>
  roundNumber: (value: unknown, digits?: number) => number | null
  formatLength: (value: unknown) => string
}) {
  use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
  type TrendSeries = Omit<LineSeriesOption, 'type'> & Pick<BarSeriesOption, 'barMaxWidth'> & { type: 'bar' | 'line' }
  const chartTheme = useReportChartTheme(() => { disposeCharts(); renderCharts() })
  const dailyPanel = ref<InstanceType<typeof ReportTrendPanel> | null>(null)
  const monthlyPanel = ref<InstanceType<typeof ReportTrendPanel> | null>(null)
  let dailyChart: ECharts | null = null
  let monthlyChart: ECharts | null = null
  const resize = useReportChartResize(
    () => [dailyPanel.value?.getChartElement(), monthlyPanel.value?.getChartElement()],
    () => pageActive.value ? [dailyChart, monthlyChart] : [],
  )

  function applyChartType(series: TrendSeries): TrendSeries {
    if (chartType.value === 'bar_line') return series
    const result = { ...series }
    delete result.areaStyle
    if (chartType.value === 'bar') {
      result.type = 'bar'
      delete result.smooth
    } else {
      result.type = 'line'
      result.smooth = true
      if (chartType.value === 'area') result.areaStyle = { opacity: 0.16 }
    }
    return result
  }

  function renderCharts({ monthly = true } = {}) {
    if (!pageActive.value) return
    const dailyChartElement = dailyPanel.value?.getChartElement()
    const monthlyChartElement = monthlyPanel.value?.getChartElement()
    if (dailyChartElement && report.value) {
      dailyChart ||= init(dailyChartElement, chartTheme.darkMode.value ? 'dark' : undefined)
      const records = dailyChartRecords.value
      dailyChart.setOption<EChartsOption>({
        backgroundColor: 'transparent',
        textStyle: { fontFamily: chartTheme.vars.value.fontFamily },
        tooltip: { trigger: 'axis', backgroundColor: chartTheme.vars.value.popoverColor, borderColor: chartTheme.vars.value.borderColor, textStyle: { color: chartTheme.vars.value.textColor1 } },
        legend: { data: ['切割长度', '坡口长度', '切割工时', '完成任务'] },
        grid: { ...createReportChartGrid(), right: 128 },
        xAxis: { type: 'category', data: records.map((row) => row.period_start.slice(5)), axisLabel: { hideOverlap: true } },
        yAxis: [
          { type: 'value', name: '长度（米）', splitLine: { lineStyle: { color: chartTheme.vars.value.dividerColor } } },
          { type: 'value', name: '工时（小时）', splitLine: { show: false } },
          { type: 'value', name: '任务数（项）', minInterval: 1, position: 'right', offset: 76, splitLine: { show: false } },
        ],
        series: ([
          { name: '切割长度', type: 'bar', data: records.map((row) => roundNumber(row.cut_length_m)), tooltip: { valueFormatter: (value) => `${formatLength(value)} 米` }, itemStyle: { color: chartTheme.colors.value.primary } },
          { name: '坡口长度', type: 'bar', data: records.map((row) => roundNumber(row.groove_length_m)), tooltip: { valueFormatter: (value) => `${formatLength(value)} 米` }, itemStyle: { color: chartTheme.colors.value.secondary } },
          { name: '切割工时', type: 'line', yAxisIndex: 1, smooth: true, data: records.map(({ work_time_seconds }) => work_time_seconds == null ? null : roundNumber(work_time_seconds / 3600)), tooltip: { valueFormatter: (value) => `${formatLength(value)} 小时` }, itemStyle: { color: chartTheme.colors.value.accent } },
          { name: '完成任务', type: 'bar', yAxisIndex: 2, data: records.map(row => row.task_count), itemStyle: { color: chartTheme.vars.value.textColor2 } },
        ] satisfies TrendSeries[]).map(applyChartType),
      }, true)
    }
    if (monthly && monthlyChartElement && monthlyReport.value) {
      monthlyChart ||= init(monthlyChartElement, chartTheme.darkMode.value ? 'dark' : undefined)
      const records = [...monthlyRecords.value].sort((left, right) => left.period_start.localeCompare(right.period_start))
      monthlyChart.setOption<EChartsOption>({
        backgroundColor: 'transparent',
        textStyle: { fontFamily: chartTheme.vars.value.fontFamily },
        tooltip: { trigger: 'axis', backgroundColor: chartTheme.vars.value.popoverColor, borderColor: chartTheme.vars.value.borderColor, textStyle: { color: chartTheme.vars.value.textColor1 } },
        legend: { data: ['切割长度', '坡口长度', '完成任务'] },
        grid: createReportChartGrid(),
        xAxis: { type: 'category', data: records.map((row) => row.period_start.slice(0, 7)), axisLabel: { hideOverlap: true } },
        yAxis: [
          { type: 'value', name: '长度（米）', splitLine: { lineStyle: { color: chartTheme.vars.value.dividerColor } } },
          { type: 'value', name: '任务数', splitLine: { show: false } },
        ],
        series: ([
          { name: '切割长度', type: 'bar', data: records.map((row) => roundNumber(row.cut_length_m)), tooltip: { valueFormatter: (value) => `${formatLength(value)} 米` }, itemStyle: { color: chartTheme.colors.value.primary } },
          { name: '坡口长度', type: 'bar', data: records.map((row) => roundNumber(row.groove_length_m)), tooltip: { valueFormatter: (value) => `${formatLength(value)} 米` }, itemStyle: { color: chartTheme.colors.value.secondary } },
          { name: '完成任务', type: 'line', yAxisIndex: 1, smooth: true, data: records.map((row) => row.task_count), itemStyle: { color: chartTheme.vars.value.textColor2 } },
        ] satisfies TrendSeries[]).map(applyChartType),
      }, true)
    }
  }

  function disposeCharts() {
    dailyChart?.dispose()
    monthlyChart?.dispose()
    dailyChart = null
    monthlyChart = null
  }

  function chartsMissing() { return !dailyChart || Boolean(monthlyReport.value && !monthlyChart) }

  return { dailyPanel, monthlyPanel, renderCharts, disposeCharts, ...resize, chartsMissing }
}
