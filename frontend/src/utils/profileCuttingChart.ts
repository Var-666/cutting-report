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

const num1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const num0 = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })
const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 3 })

function isDarkColor(color: string) {
  if (color.startsWith('#')) {
    const hex = color.slice(1)
    const full = hex.length === 3 ? hex.split('').map(c => c + c).join('') : hex
    const r = parseInt(full.slice(0, 2), 16)
    const g = parseInt(full.slice(2, 4), 16)
    const b = parseInt(full.slice(4, 6), 16)
    return (r * 299 + g * 587 + b * 114) / 1000 < 128
  }
  const match = color.match(/[\d.]+/g)
  if (match && match.length >= 3) {
    return (Number(match[0]) * 299 + Number(match[1]) * 587 + Number(match[2]) * 114) / 1000 < 128
  }
  return false
}

function niceCeil(value: number, steps = 4) {
  if (!Number.isFinite(value) || value <= 0) return steps
  const raw = value / steps
  const mag = 10 ** Math.floor(Math.log10(raw))
  const norm = raw / mag
  const step = norm <= 1 ? 1 : norm <= 1.5 ? 1.5 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 3 ? 3 : norm <= 4 ? 4 : norm <= 5 ? 5 : norm <= 6 ? 6 : norm <= 8 ? 8 : 10
  return step * mag * steps
}

function dot(color: string) {
  return `<span style="display:inline-block;width:6px;height:6px;border-radius:99px;background:${color};margin-right:6px;"></span>`
}

export function coverageLabel(value: number | null) {
  if (value === null) return '—'
  if (value > 0 && value < 0.01) return '<0.01%'
  if (value > 99.99 && value < 100) return '>99.99%'
  return `${value.toFixed(1)}%`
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

function bucketLabel(period: string, granularity: 'hour' | 'day' | 'month') {
  if (granularity === 'hour') return period.slice(11, 16)
  if (granularity === 'month') return `${period.slice(5, 7)}月`
  return period.slice(5, 10)
}

function barGradient(top: string, bottom: string) {
  return {
    type: 'linear' as const,
    x: 0,
    y: 0,
    x2: 0,
    y2: 1,
    colorStops: [{ offset: 0, color: top }, { offset: 1, color: bottom }],
  }
}

/** 生产趋势：零件切割 (m) + 整料切割 (m) 双轴半透明渐变柱状图 */
export function profileProductionOption(
  rows: ProfileCuttingBucket[],
  granularity: 'hour' | 'day',
  theme: ChartPalette,
): EChartsOption {
  const dark = isDarkColor(theme.cardColor)
  const tealSolid = dark ? '#2dd4bf' : '#0d9488'
  const tealGrad = barGradient(dark ? 'rgba(45,212,191,0.65)' : 'rgba(13,148,136,0.62)', dark ? 'rgba(45,212,191,0.08)' : 'rgba(13,148,136,0.10)')
  const skySolid = dark ? '#38bdf8' : '#0284c7'
  const skyGrad = barGradient(dark ? 'rgba(56,189,248,0.60)' : 'rgba(2,132,199,0.56)', dark ? 'rgba(56,189,248,0.06)' : 'rgba(2,132,199,0.08)')
  const axisText = dark ? '#9ca3af' : '#64748b'
  const gridLine = dark ? 'rgba(255,255,255,0.07)' : 'rgba(15,23,42,0.065)'

  const maxVal = niceCeil(Math.max(
    0,
    ...rows.map(r => r.activity.part_length_m ?? 0),
    ...rows.map(r => r.cut_length_m ?? 0),
  ) * 1.08, 4)

  return {
    animationDuration: 360,
    grid: { left: 40, right: 40, top: 16, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      confine: true,
      axisPointer: { type: 'shadow', shadowStyle: { color: dark ? 'rgba(255,255,255,0.035)' : 'rgba(15,23,42,0.03)' } },
      backgroundColor: dark ? 'rgba(24,24,27,0.96)' : 'rgba(17,24,39,0.94)',
      borderColor: 'rgba(255,255,255,0.08)',
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: '#f8fafc', fontSize: 12 },
      formatter: params => {
        const list = Array.isArray(params) ? params : [params]
        const row = rows[list[0]?.dataIndex ?? 0]
        const pLen = row.activity.part_length_m != null ? `${num1.format(row.activity.part_length_m)} m` : '待核对'
        const cLen = row.cut_length_m != null ? `${num1.format(row.cut_length_m)} m` : '待核对'
        return `<div style="font-weight:650;margin-bottom:4px;">${bucketLabel(row.period, granularity)}</div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;color:#e2e8f0;"><span>${dot(tealSolid)}零件切割</span><b style="color:#fff;">${pLen}</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot(skySolid)}整料切割</span><b style="color:#fff;">${cLen}</b></div>`
      },
    },
    xAxis: {
      type: 'category',
      data: rows.map(r => r.period),
      axisLine: { lineStyle: { color: gridLine } },
      axisTick: { show: false },
      axisLabel: { color: axisText, fontSize: 12, margin: 9, formatter: (v: string) => bucketLabel(v, granularity) },
    },
    yAxis: [
      {
        type: 'value', min: 0, max: maxVal, interval: maxVal / 4,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { lineStyle: { color: gridLine, type: 'solid' } },
      },
      {
        type: 'value', min: 0, max: maxVal, interval: maxVal / 4,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '零件切割', type: 'bar', yAxisIndex: 0,
        data: rows.map(r => r.activity.part_length_m),
        barMaxWidth: 20, barGap: '20%',
        itemStyle: { borderRadius: [4, 4, 0, 0], color: tealGrad },
      },
      {
        name: '整料切割', type: 'bar', yAxisIndex: 1,
        data: rows.map(r => r.cut_length_m),
        barMaxWidth: 20,
        itemStyle: { borderRadius: [4, 4, 0, 0], color: skyGrad },
      },
    ],
  }
}

/** 设备运行趋势：运行(分) + 待机(分) 渐变双柱 + 稼动率(%) 平滑曲线 */
export function profileRunOption(
  rows: ProfileCuttingBucket[],
  granularity: 'hour' | 'day',
  theme: ChartPalette,
): EChartsOption {
  const dark = isDarkColor(theme.cardColor)
  const tealSolid = dark ? '#2dd4bf' : '#0d9488'
  const tealGrad = barGradient(dark ? 'rgba(45,212,191,0.65)' : 'rgba(13,148,136,0.62)', dark ? 'rgba(45,212,191,0.08)' : 'rgba(13,148,136,0.10)')
  const skySolid = dark ? '#38bdf8' : '#0284c7'
  const skyGrad = barGradient(dark ? 'rgba(56,189,248,0.60)' : 'rgba(2,132,199,0.56)', dark ? 'rgba(56,189,248,0.06)' : 'rgba(2,132,199,0.08)')
  const amberSolid = dark ? '#f59e0b' : '#d97706'
  const axisText = dark ? '#9ca3af' : '#64748b'
  const gridLine = dark ? 'rgba(255,255,255,0.07)' : 'rgba(15,23,42,0.065)'

  const runMins = rows.map(r => r.activity.utilization === null ? null : r.activity.running / 60)
  const idleMins = rows.map(r => r.activity.utilization === null ? null : r.activity.idle / 60)
  const maxMin = niceCeil(Math.max(
    granularity === 'hour' ? 60 : 0,
    ...runMins.map(v => v ?? 0),
    ...idleMins.map(v => v ?? 0),
  ), 4)

  return {
    animationDuration: 360,
    grid: { left: 40, right: 40, top: 16, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      confine: true,
      axisPointer: { type: 'shadow', shadowStyle: { color: dark ? 'rgba(255,255,255,0.035)' : 'rgba(15,23,42,0.03)' } },
      backgroundColor: dark ? 'rgba(24,24,27,0.96)' : 'rgba(17,24,39,0.94)',
      borderColor: 'rgba(255,255,255,0.08)',
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: '#f8fafc', fontSize: 12 },
      formatter: params => {
        const list = Array.isArray(params) ? params : [params]
        const idx = list[0]?.dataIndex ?? 0
        const row = rows[idx]
        const run = runMins[idx] != null ? `${num1.format(runMins[idx])} 分` : '—'
        const idle = idleMins[idx] != null ? `${num1.format(idleMins[idx])} 分` : '—'
        const util = row.activity.utilization != null ? `${num1.format(row.activity.utilization)}%` : '—'
        return `<div style="font-weight:650;margin-bottom:4px;">${bucketLabel(row.period, granularity)}</div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;color:#e2e8f0;"><span>${dot(tealSolid)}运行</span><b style="color:#fff;">${run}</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot(skySolid)}待机</span><b style="color:#fff;">${idle}</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot(amberSolid)}稼动率</span><b style="color:#fff;">${util}</b></div>`
      },
    },
    xAxis: {
      type: 'category',
      data: rows.map(r => r.period),
      axisLine: { lineStyle: { color: gridLine } },
      axisTick: { show: false },
      axisLabel: { color: axisText, fontSize: 12, margin: 9, formatter: (v: string) => bucketLabel(v, granularity) },
    },
    yAxis: [
      {
        type: 'value', min: 0, max: maxMin, interval: maxMin / 4,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { lineStyle: { color: gridLine, type: 'solid' } },
      },
      {
        type: 'value', min: 0, max: 100, interval: 25,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => `${v}` },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '运行', type: 'bar', yAxisIndex: 0, data: runMins,
        barMaxWidth: 18, barGap: '20%',
        itemStyle: { borderRadius: [4, 4, 0, 0], color: tealGrad },
      },
      {
        name: '待机', type: 'bar', yAxisIndex: 0, data: idleMins,
        barMaxWidth: 18,
        itemStyle: { borderRadius: [4, 4, 0, 0], color: skyGrad },
      },
      {
        name: '稼动率', type: 'line', yAxisIndex: 1,
        data: rows.map(r => r.activity.utilization),
        smooth: 0.38, symbol: 'circle', symbolSize: 6.5, showSymbol: rows.length <= 24,
        lineStyle: { color: amberSolid, width: 2.2 },
        itemStyle: { color: dark ? '#1c1c1f' : '#ffffff', borderColor: amberSolid, borderWidth: 2 },
      },
    ],
  }
}

/** 近 12 个月生产统计：整料切割 (m) + 完工零件 (件) 双轴渐变双柱 */
export function profileMonthlyOption(rows: ProfileCuttingBucket[], theme: ChartPalette): EChartsOption {
  const ordered = [...rows].reverse()
  const dark = isDarkColor(theme.cardColor)
  const tealSolid = dark ? '#2dd4bf' : '#0d9488'
  const tealGrad = barGradient(dark ? 'rgba(45,212,191,0.65)' : 'rgba(13,148,136,0.62)', dark ? 'rgba(45,212,191,0.08)' : 'rgba(13,148,136,0.10)')
  const skySolid = dark ? '#38bdf8' : '#0284c7'
  const skyGrad = barGradient(dark ? 'rgba(56,189,248,0.60)' : 'rgba(2,132,199,0.56)', dark ? 'rgba(56,189,248,0.06)' : 'rgba(2,132,199,0.08)')
  const amberSolid = dark ? '#f59e0b' : '#d97706'
  const axisText = dark ? '#9ca3af' : '#64748b'
  const gridLine = dark ? 'rgba(255,255,255,0.07)' : 'rgba(15,23,42,0.065)'

  const lenMax = niceCeil(Math.max(0, ...ordered.map(r => r.cut_length_m ?? 0)) * 1.08, 4)
  const partMax = niceCeil(Math.max(0, ...ordered.map(r => r.activity.completed_parts)) * 1.08, 4)

  return {
    animationDuration: 360,
    grid: { left: 48, right: 44, top: 14, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      confine: true,
      axisPointer: { type: 'shadow', shadowStyle: { color: dark ? 'rgba(255,255,255,0.035)' : 'rgba(15,23,42,0.03)' } },
      backgroundColor: dark ? 'rgba(24,24,27,0.96)' : 'rgba(17,24,39,0.94)',
      borderColor: 'rgba(255,255,255,0.08)',
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: '#f8fafc', fontSize: 12 },
      formatter: params => {
        const list = Array.isArray(params) ? params : [params]
        const row = ordered[list[0]?.dataIndex ?? 0]
        const cLen = row.cut_length_m != null ? `${num1.format(row.cut_length_m)} m` : '待核对'
        const util = row.activity.utilization != null ? `${num1.format(row.activity.utilization)}%` : '—'
        return `<div style="font-weight:650;margin-bottom:4px;">${row.period.slice(0, 7)}</div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;color:#e2e8f0;"><span>${dot(tealSolid)}整料切割</span><b style="color:#fff;">${cLen}</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot(skySolid)}完工零件</span><b style="color:#fff;">${num0.format(row.activity.completed_parts)} 件</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot(amberSolid)}稼动率</span><b style="color:#fff;">${util}</b></div>`
      },
    },
    xAxis: {
      type: 'category',
      data: ordered.map(r => r.period),
      axisLine: { lineStyle: { color: gridLine } },
      axisTick: { show: false },
      axisLabel: { color: axisText, fontSize: 12, margin: 9, formatter: (v: string) => bucketLabel(v, 'month') },
    },
    yAxis: [
      {
        type: 'value', min: 0, max: lenMax, interval: lenMax / 4,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { lineStyle: { color: gridLine, type: 'solid' } },
      },
      {
        type: 'value', min: 0, max: partMax, interval: partMax / 4,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '整料切割', type: 'bar', yAxisIndex: 0,
        data: ordered.map(r => r.cut_length_m),
        barMaxWidth: 20, barGap: '20%',
        itemStyle: { borderRadius: [4, 4, 0, 0], color: tealGrad },
      },
      {
        name: '完工零件', type: 'bar', yAxisIndex: 1,
        data: ordered.map(r => r.activity.completed_parts),
        barMaxWidth: 20,
        itemStyle: { borderRadius: [4, 4, 0, 0], color: skyGrad },
      },
    ],
  }
}

export function profileCuttingChartOption(
  rows: ProfileCuttingBucket[],
  metricKey: ProfileCuttingMetric,
  granularity: 'hour' | 'day' | 'month',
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
      axisLabel: { hideOverlap: true, showMaxLabel: true, color: textColor2, formatter: value => bucketLabel(value, granularity) },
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
