import { chartLabelSize } from '../theme/reportVariables'
import type { EChartsOption, LineSeriesOption } from 'echarts'
import type { GlobalTheme } from 'naive-ui'
import { colord } from 'colord'
import type { WeldingDailyRow, WeldingMonthlyRow } from '../types/welding'
import { formatChineseMonth } from './dateDisplay'
import type { weldingProcessRows } from './weldingReport'

export type WeldingProductionMetric = 'weld_length_m' | 'involved_part_count'

export function weldingMonthlyTrendOption(rows: WeldingMonthlyRow[], theme: NonNullable<GlobalTheme['common']>): EChartsOption {
  const months = [...rows].sort((left, right) => left.production_month.localeCompare(right.production_month))
  return weldingProductionTrendOption(months.map(row => ({ ...row, production_date: row.production_month })), theme, 'weld_length_m', true)
}

export function weldingProductionTrendOption(rows: Pick<WeldingDailyRow, 'production_date' | WeldingProductionMetric>[], theme: NonNullable<GlobalTheme['common']>, metric: WeldingProductionMetric, monthly = false): EChartsOption {
  const { primaryColor, successColor, warningColor, dividerColor, textColor2, textColor3, cardColor } = theme
  const countColor = primaryColor === successColor ? warningColor : successColor
  const showLength = metric === 'weld_length_m'
  const showLabels = rows.length <= 14
  const zoom = rows.length > 31
  const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
  const axisLabel = { color: textColor3, fontSize: chartLabelSize, hideOverlap: true }
  function axis(length: boolean, gridIndex = 0) {
    return {
      type: 'value' as const, gridIndex, name: length ? 'm' : '件', minInterval: length ? 0 : 1,
      nameTextStyle: { color: textColor2, fontWeight: 600, fontSize: chartLabelSize },
      axisTick: { show: false }, axisLine: { show: false }, axisLabel, nameGap: monthly ? 5 : 12, splitNumber: monthly ? 2 : 4,
      splitLine: { lineStyle: { color: dividerColor, type: 'dashed' as const } },
    }
  }
  function line(length: boolean): LineSeriesOption {
    const color = length ? primaryColor : countColor
    return {
      name: length ? '焊接长度' : '焊接件数', type: 'line', xAxisIndex: length ? 0 : 1, yAxisIndex: length ? 0 : 1,
      data: rows.map(row => length ? row.weld_length_m : row.involved_part_count),
      smooth: 0.25, smoothMonotone: 'x', symbol: 'circle', symbolSize: length ? 7 : 5, showSymbol: showLabels,
      lineStyle: { width: length ? 3 : 2, color, type: length ? 'solid' : 'dashed' },
      itemStyle: { color: cardColor, borderColor: color, borderWidth: 2 },
      areaStyle: length ? { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [
        { offset: 0, color: colord(color).alpha(0.27).toRgbString() },
        { offset: 1, color: colord(color).alpha(0.025).toRgbString() },
      ] } } : undefined,
    }
  }
  const timeline = {
    type: 'category' as const, data: rows.map(row => row.production_date), axisLine: { show: false }, axisTick: { show: false },
    axisLabel: { ...axisLabel, margin: 12, showMaxLabel: true, formatter: (value: string) => monthly ? `${Number(value.slice(5))}月` : value.slice(5) },
  }
  return {
    color: monthly ? [primaryColor, countColor] : [primaryColor],
    grid: monthly ? [
      { left: 66, right: 18, top: 36, height: '34%' },
      { left: 66, right: 18, top: '58%', bottom: 27 },
    ] : { left: 16, right: 24, top: 29, bottom: zoom ? 34 : 8, containLabel: true },
    legend: monthly ? { top: 2, selectedMode: false, textStyle: { color: textColor2 } } : undefined,
    axisPointer: monthly ? { link: [{ xAxisIndex: [0, 1] }] } : undefined,
    tooltip: {
      trigger: 'axis', confine: true, renderMode: 'richText', padding: [8, 12],
      axisPointer: { type: 'line', label: { show: false }, lineStyle: { color: textColor3, type: 'dashed' } },
      formatter: points => {
        const point = Array.isArray(points) ? points[0] : points
        const row = rows[point.dataIndex]
        const period = monthly ? formatChineseMonth(row.production_date) : row.production_date
        return `${period}\n焊接长度  ${number.format(row.weld_length_m)} m\n焊接件数  ${row.involved_part_count} 件`
      },
    },
    xAxis: monthly ? [
      { ...timeline, axisLabel: { show: false } },
      { ...timeline, gridIndex: 1 },
    ] : timeline,
    yAxis: monthly ? [axis(true), axis(false, 1)] : axis(showLength),
    dataZoom: zoom ? [{ type: 'slider', xAxisIndex: 0, bottom: 8, height: 14, showDataShadow: false, showDetail: false, borderColor: dividerColor }] : [],
    series: monthly ? [line(true), line(false)] : showLength ? [line(true)] : [{
        name: '焊接件数', type: 'bar', data: rows.map(row => row.involved_part_count),
        barMaxWidth: 24, itemStyle: { color: colord(primaryColor).alpha(0.78).toRgbString(), borderRadius: [5, 5, 0, 0] },
        label: { show: showLabels, position: 'top', color: textColor2, fontSize: chartLabelSize, distance: 6 },
      }],
  }
}

export function weldingProcessOption(rows: ReturnType<typeof weldingProcessRows>, colors: string[]): EChartsOption {
  return {
    color: colors, tooltip: { trigger: 'item', confine: true, valueFormatter: value => `${value} m` },
    series: [{ type: 'pie', radius: ['72%', '94%'], label: { show: false }, emphasis: { label: { show: false } },
      data: rows.filter(row => row.length !== null && row.length > 0).map(row => ({ name: row.name, value: row.length! })) }],
  }
}
