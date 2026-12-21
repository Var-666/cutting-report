import type { EChartsOption } from 'echarts'
import type { ChartPalette } from '@/theme/reportVariables'
import type { ProfileCuttingBucket } from '../api/generated/types.gen'

export const profileCuttingMetrics = {
  completed_parts: { name: '完工零件', unit: '件', type: 'bar' },
  part_length_m: { name: '零件切割长度', unit: '米', type: 'line' },
  running: { name: '运行', unit: '分钟', type: 'bar' },
  idle: { name: '待机', unit: '分钟', type: 'bar' },
  utilization: { name: '稼动率', unit: '%', type: 'line' },
  lot_count: { name: '完工原料', unit: '份', type: 'bar' },
  part_count: { name: '套料零件', unit: '件', type: 'bar' },
  cut_length_m: { name: '整料切割长度', unit: '米', type: 'line' },
  hole_count: { name: '开孔数', unit: '个', type: 'bar' },
} as const
export type ProfileCuttingMetric = keyof typeof profileCuttingMetrics
const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 3 })

export function coverageLabel(value: number | null) {
  if (value === null) return '—'
  if (value > 0 && value < 0.01) return '<0.01%'
  if (value > 99.99 && value < 100) return '>99.99%'
  return `${Number(value.toFixed(2))}%`
}

export { formatSeconds as machineTime } from './dateDisplay'

export function metricValue(row: ProfileCuttingBucket, key: ProfileCuttingMetric) {
  switch (key) {
    case 'running':
    case 'idle':
      return row.activity.utilization === null ? null : row.activity[key] / 60
    case 'utilization':
    case 'completed_parts':
    case 'part_length_m':
      return row.activity[key]
    default:
      return row[key]
  }
}

export function formatProfileCuttingMetric(value: number | null) {
  return value === null ? '待核对' : number.format(value)
}

export function profileCuttingChartOption(
  rows: ProfileCuttingBucket[], metricKey: ProfileCuttingMetric, granularity: 'hour' | 'day' | 'month',
  theme: ChartPalette,
): EChartsOption {
  const { textColor2, dividerColor } = theme
  const colors: Partial<Record<ProfileCuttingMetric, string>> = {
    part_length_m: theme.lengthColor, cut_length_m: theme.lengthColor, running: theme.durationColor,
    idle: theme.warningColor, lot_count: theme.successColor,
  }
  const metric = profileCuttingMetrics[metricKey]
  const zoom = rows.length > 31
  const data = rows.map(row => metricValue(row, metricKey))
  const labels = rows.map(row => granularity === 'hour' ? row.period.slice(11, 16)
    : row.period.slice(0, granularity === 'month' ? 7 : 10))
  return {
    color: [colors[metricKey] ?? theme.infoColor],
    tooltip: {
      trigger: 'axis', confine: true, renderMode: 'richText',
      valueFormatter: value => typeof value === 'number' ? `${formatProfileCuttingMetric(value)} ${metric.unit}` : formatProfileCuttingMetric(null),
    },
    grid: { left: 12, right: 16, top: 30, bottom: zoom ? 32 : 8, containLabel: true },
    xAxis: {
      type: 'category', data: labels,
      axisLabel: { hideOverlap: true, showMaxLabel: true, color: textColor2,
        formatter: value => granularity === 'hour' ? value : granularity === 'month' ? `${Number(value.slice(5))}月` : value.slice(5) },
    },
    yAxis: {
      type: 'value', name: metric.unit, minInterval: ['件', '份', '个'].includes(metric.unit) ? 1 : 0,
      axisLabel: { color: textColor2 }, splitLine: { lineStyle: { color: dividerColor, type: 'dashed' } },
    },
    dataZoom: zoom ? [{ type: 'slider', bottom: 4, height: 14, showDataShadow: false }] : [],
    series: metric.type === 'line'
      ? [{ name: metric.name, type: 'line', data, lineStyle: { width: 2 }, showSymbol: data.length < 25 }]
      : [{ name: metric.name, type: 'bar', data, barMaxWidth: 24, itemStyle: { borderRadius: [4, 4, 0, 0] } }],
  }
}
