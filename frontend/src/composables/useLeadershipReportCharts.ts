import type { Ref } from 'vue'
import type { useLeadershipReportData } from './useLeadershipReportData'
import type { LeadershipPeriodRecord, LeadershipReport } from '../types/reports'
import type { LineSeriesOption, YAXisComponentOption } from 'echarts'
import { useReportTrendCharts } from './useReportTrendCharts'

type TrendSeries = Omit<LineSeriesOption, 'type'> & { name: string; type: 'bar' | 'line'; barMaxWidth?: number }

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
  function applyChartType(series: TrendSeries): TrendSeries {
    if (chartType.value === 'bar_line' && series.type === 'line') return series
    if (chartType.value === 'bar' || chartType.value === 'bar_line') {
      const { smooth, ...bar } = series
      return { ...bar, type: 'bar', barMaxWidth: 30 }
    }
    const line: TrendSeries = { ...series, type: 'line', smooth: true }
    if (chartType.value === 'area') line.areaStyle = { opacity: 0.16 }
    return line
  }

  const { primaryPanel: dailyPanel, ...charts } = useReportTrendCharts(pageActive, report, monthlyReport, (monthly, theme) => {
    const rows = monthly
      ? [...monthlyRecords.value].sort((a, b) => a.period_start.localeCompare(b.period_start))
      : dailyChartRecords.value
    const { lengthColor, durationColor, warningColor, infoColor, dividerColor } = theme.vars.value
    const yAxis: YAXisComponentOption[] = [
      { type: 'value', name: '长度（米）', splitLine: { lineStyle: { color: dividerColor } } },
      { type: 'value', name: monthly ? '任务数' : '工时（小时）', splitLine: { show: false } },
    ]
    const series: TrendSeries[] = [
      { name: '切割长度', type: 'bar', data: rows.map(row => roundNumber(row.cut_length_m)), tooltip: { valueFormatter: value => `${formatLength(value)} 米` }, itemStyle: { color: lengthColor } },
      { name: '坡口长度', type: 'bar', data: rows.map(row => roundNumber(row.groove_length_m)), tooltip: { valueFormatter: value => `${formatLength(value)} 米` }, itemStyle: { color: warningColor } },
    ]
    if (monthly) {
      series.push({
        name: '完成任务', type: 'line', yAxisIndex: 1, smooth: true, itemStyle: { color: infoColor },
        data: rows.map(row => row.task_count),
      })
    } else {
      series.push({
        name: '切割工时', type: 'line', yAxisIndex: 1, smooth: true, itemStyle: { color: durationColor },
        data: rows.map(({ work_time_seconds }) => work_time_seconds == null ? null : roundNumber(work_time_seconds / 3600)),
        tooltip: { valueFormatter: value => `${formatLength(value)} 小时` },
      })
    }
    return {
      legend: { data: series.map(item => item.name) },
      xAxis: { type: 'category', data: rows.map(row => monthly ? row.period_start.slice(0, 7) : row.period_start.slice(5)), axisLabel: { hideOverlap: true } },
      yAxis,
      series: series.map(applyChartType),
    }
  })
  return { dailyPanel, ...charts }
}
