import type { Ref } from 'vue'
import type { EnergyPeriodReport, EnergyTask, TaskEnergyReport } from '../types/energy'
import { useReportTrendCharts } from './useReportTrendCharts'

export function useEnergyReportCharts({ taskDay, monthlyReport, taskChartRows, summaryChartRows, units, format, chartType, pageActive }: {
  taskDay: Ref<TaskEnergyReport | null>
  monthlyReport: Ref<EnergyPeriodReport | null>
  taskChartRows: Ref<EnergyTask[]>
  summaryChartRows: Ref<EnergyPeriodReport['rows']>
  units: Ref<TaskEnergyReport['units']>
  format: (value: unknown, digits?: number) => string
  chartType: Ref<string>
  pageActive: Ref<boolean>
}) {
  function chartValue(value: unknown) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return null
    return Number(Number(value).toFixed(1))
  }

  const { primaryPanel: taskPanel, monthlyPanel: periodPanel, renderCharts: render, ...charts } =
    useReportTrendCharts(pageActive, taskDay, monthlyReport, (monthly, chartTheme) => {
      const rows = monthly
        ? summaryChartRows.value.map(row => ({ label: row.report_date, electricity: row.electricity.value, gas: row.gas.value }))
        : taskChartRows.value.map(row => ({
            label: `${String(row.production_time || '').slice(5, 16).replace('T', ' ')} ${row.segment_name || ''}`,
            electricity: row.electricity_consumption, gas: row.gas_consumption,
          }))
      const line = chartType.value === 'line'
      return {
        legend: { data: ['电耗', '气耗'] },
        xAxis: { type: 'category', data: rows.map(row => row.label), axisLabel: { hideOverlap: true } },
        yAxis: [
          { type: 'value', name: `电耗\n${units.value.electricity}`, splitLine: { lineStyle: { color: chartTheme.vars.value.dividerColor } } },
          { type: 'value', name: `气耗\n${units.value.gas}`, splitLine: { show: false } },
        ],
        series: [
          { name: '电耗', type: line ? 'line' : 'bar', smooth: line, yAxisIndex: 0, data: rows.map((row) => chartValue(row.electricity)), tooltip: { valueFormatter: (value) => format(value) }, itemStyle: { color: chartTheme.colors.value.primary } },
          { name: '气耗', type: chartType.value === 'bar' ? 'bar' : 'line', smooth: chartType.value !== 'bar', yAxisIndex: 1, data: rows.map((row) => chartValue(row.gas)), tooltip: { valueFormatter: (value) => format(value) }, itemStyle: { color: chartType.value === 'bar_line' ? chartTheme.colors.value.accent : chartTheme.colors.value.secondary } },
        ],
      }
    })

  function renderCharts({ task = true, summary = true } = {}) {
    render({ primary: task, monthly: summary })
  }

  return { taskPanel, periodPanel, renderCharts, ...charts }
}
