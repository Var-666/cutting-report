import type { EChartsOption } from 'echarts'
import type { GlobalTheme } from 'naive-ui'
import type { ProfileCuttingBucket } from '../api/generated/types.gen'

export const profileCuttingMetrics = {
  lot_count: { name: '完工原料', unit: '份', type: 'bar' },
  part_count: { name: '套料零件', unit: '件', type: 'bar' },
  cut_length_m: { name: '切割长度', unit: '米', type: 'line' },
  hole_count: { name: '开孔数', unit: '个', type: 'bar' },
} as const
export type ProfileCuttingMetric = keyof typeof profileCuttingMetrics
const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 3 })

export function formatProfileCuttingMetric(value: number | null) {
  return value === null ? '待核对' : number.format(value)
}

export function profileCuttingChartOption(
  rows: ProfileCuttingBucket[], metricKey: ProfileCuttingMetric, granularity: 'hour' | 'day' | 'month',
  theme: NonNullable<GlobalTheme['common']>,
): EChartsOption {
  const { primaryColor, textColor2, dividerColor } = theme
  const metric = profileCuttingMetrics[metricKey]
  const zoom = rows.length > 31
  const data = rows.map(row => row[metricKey])
  const labels = rows.map(row => granularity === 'hour' ? row.period.slice(11, 16)
    : row.period.slice(0, granularity === 'month' ? 7 : 10))
  return {
    color: [primaryColor],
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
      type: 'value', name: metric.unit, minInterval: metricKey === 'cut_length_m' ? 0 : 1,
      axisLabel: { color: textColor2 }, splitLine: { lineStyle: { color: dividerColor, type: 'dashed' } },
    },
    dataZoom: zoom ? [{ type: 'slider', bottom: 4, height: 14, showDataShadow: false }] : [],
    series: metric.type === 'line'
      ? [{ name: metric.name, type: 'line', data, lineStyle: { width: 2 }, showSymbol: data.length < 25 }]
      : [{ name: metric.name, type: 'bar', data, barMaxWidth: 24, itemStyle: { borderRadius: [4, 4, 0, 0] } }],
  }
}
