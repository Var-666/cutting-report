import { chartLabelSize } from '../theme/reportVariables'
import type { PdmCounts, PdmStatisticsReport, PdmSummaryTable } from '../api/generated/types.gen'
import { clonePdmFilters } from './pdmFilters'
import type { PdmDocumentKind, PdmFilters } from './pdmFilters'
import type { EChartsOption } from 'echarts'
import { colord } from 'colord'

export interface PdmPanelData {
  table: PdmSummaryTable
  filters: PdmFilters
}

interface PdmReportSection {
  key: string
  kind: PdmDocumentKind
  title: string
  groupBy: 'summary'
}

export const pdmReportSections: readonly PdmReportSection[] = [
  { key: 'equipment:summary', kind: 'equipment', title: '设备资料 · 所有项目汇总表', groupBy: 'summary' },
  { key: 'drawing:summary', kind: 'drawing', title: '详设图纸 · 所有项目汇总表', groupBy: 'summary' },
]

export interface PdmReportRegion {
  meta?: PdmStatisticsReport['meta']
  section: PdmReportSection
  filters: PdmFilters
  panel?: PdmPanelData
}

export function pdmReportRegion(section: PdmReportSection, filters: PdmFilters, report: PdmStatisticsReport): PdmReportRegion {
  const applied = clonePdmFilters(filters)
  applied.documentKinds = [section.kind]
  applied.groupBy = section.groupBy
  const table = report.tables.find(item => item.key === section.key)
  return { section, filters: applied, meta: report.meta, panel: table && { table, filters: applied } }
}

export function pdmRowTotals(rows: PdmCounts[]): PdmCounts {
  const total = rows.reduce((sum, row) => sum + row.total, 0)
  const on_time = rows.reduce((sum, row) => sum + row.on_time, 0)
  const completed = rows.reduce((sum, row) => sum + row.completed, 0)
  return { total, completed, on_time,
    on_time_rate: total ? 100 * on_time / total : null,
    total_rate: total ? 100 * completed / total : null,
  }
}

export function pdmChartRows(table: PdmSummaryTable, detail = false) {
  return table.rows.filter(row => table.group_label && !detail ? row.subtotal : !row.subtotal)
}

export function formatPdmRate(value: number | null) {
  return value === null ? '—' : `${value.toFixed(2)}%`
}

export function pdmCompletionChartOption(table: PdmSummaryTable, colors: { onTime: string; total: string; text: string; border: string; divider: string }, detail = false): EChartsOption {
  const rows = pdmChartRows(table, detail)
  function groupLabel(name: string) {
    const parts = name.split(' · ')
    if (parts.length === 2 && parts.every(part => part.length <= 12)) return parts.join('\n')
    return name.length > 10 ? name.slice(0, 10) + '…' : name
  }
  const axisLabel = (value: string) => detail ? groupLabel(value) : value.replace('-', '\n')
  const labels = rows.map(row => detail ? row.group_name ?? '' : row.category)
  const twoLines = labels.some(value => axisLabel(value).includes('\n'))
  const label = { show: true, position: 'top' as const, distance: 8, color: colors.text, fontSize: chartLabelSize, fontWeight: 600,
    formatter: ({ value }: { value: unknown }) => typeof value === 'number' ? formatPdmRate(value) : '' }
  return {
    grid: { left: 24, right: 28, top: 68, bottom: 40, containLabel: true },
    legend: { top: 12, left: 'center', icon: 'circle', itemWidth: 8, itemHeight: 8, itemGap: 24,
      data: ['按时完成率', '总完成率'], textStyle: { color: colors.text, fontSize: chartLabelSize, padding: [0, 0, 0, 4] } },
    tooltip: { trigger: 'axis', confine: true, padding: [12, 16], borderWidth: 1,
      extraCssText: 'border-radius:12px;box-shadow:0 8px 28px rgba(15,23,42,.12);',
      axisPointer: { type: 'shadow', shadowStyle: { color: colord(colors.text).alpha(0.035).toRgbString() } },
      valueFormatter: value => typeof value === 'number' ? formatPdmRate(value) : '—' },
    xAxis: { type: 'category', data: labels, name: detail ? table.group_label ?? '资料类型' : '资料类型',
      nameLocation: 'middle', nameGap: twoLines ? 58 : 42, nameTextStyle: { color: colors.text, fontSize: chartLabelSize },
      axisLabel: { interval: 0, hideOverlap: true, margin: 12, fontSize: chartLabelSize, lineHeight: 16, color: colors.text, formatter: axisLabel },
      axisTick: { show: false }, axisLine: { lineStyle: { color: colors.border } } },
    yAxis: { type: 'value', name: '完成率（%）', min: 0, max: 100,
      nameGap: 20, nameTextStyle: { color: colors.text, fontSize: chartLabelSize },
      axisLine: { show: false }, axisTick: { show: false }, axisLabel: { formatter: '{value}%', color: colors.text, fontSize: chartLabelSize, margin: 12 },
      splitLine: { lineStyle: { color: colors.divider, type: 'dashed', opacity: 0.75 } } },
    series: [
      { name: '按时完成率', color: colors.onTime, data: rows.map(row => row.on_time_rate) },
      { name: '总完成率', color: colors.total, data: rows.map(row => row.total_rate) },
    ].map(series => ({
      name: series.name, data: series.data, type: 'bar' as const, barMaxWidth: 34, barGap: '70%',
      label, labelLayout: { hideOverlap: true },
      itemStyle: { borderRadius: [6, 6, 0, 0], color: {
        type: 'linear' as const, x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [{ offset: 0, color: colord(series.color).lighten(0.12).toHex() }, { offset: 1, color: series.color }],
      } },
      emphasis: { focus: 'series' as const, itemStyle: { color: series.color } },
    })),
  }
}

export function unassignedPdmRows(table: PdmSummaryTable): number {
  return table.group_label
    ? table.totals.total - table.rows.filter(row => !row.subtotal).reduce((sum, row) => sum + row.total, 0) : 0
}
