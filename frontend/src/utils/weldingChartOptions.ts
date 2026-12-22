import type { EChartsOption } from 'echarts'
import type { ChartPalette } from '@/theme/reportVariables'
import type { WeldingDailyRow, WeldingMonthlyRow } from '../types/welding'
import { formatChineseMonth } from './dateDisplay'
import type { weldingProcessRows } from './weldingReport'

function isDarkColor(color: string) {
  const match = color.match(/[\d.]+/g)
  if (color.startsWith('#')) {
    const hex = color.slice(1)
    const full = hex.length === 3 ? hex.split('').map(c => c + c).join('') : hex
    const r = parseInt(full.slice(0, 2), 16)
    const g = parseInt(full.slice(2, 4), 16)
    const b = parseInt(full.slice(4, 6), 16)
    return (r * 299 + g * 587 + b * 114) / 1000 < 128
  }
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

export function weldingMonthlyTrendOption(rows: WeldingMonthlyRow[], theme: ChartPalette): EChartsOption {
  const months = [...rows].sort((left, right) => left.production_month.localeCompare(right.production_month))
  return weldingProductionTrendOption(
    months.map(row => ({ ...row, production_date: row.production_month })),
    theme,
    true,
  )
}

export function weldingProductionTrendOption(
  rows: Pick<WeldingDailyRow, 'production_date' | 'weld_length_m' | 'involved_part_count' | 'working_hours'>[],
  theme: ChartPalette,
  monthly = false,
): EChartsOption {
  const dark = isDarkColor(theme.cardColor)
  const tealSolid = dark ? '#2dd4bf' : '#0d9488'
  const tealTop = dark ? 'rgba(45, 212, 191, 0.65)' : 'rgba(13, 148, 136, 0.62)'
  const tealBot = dark ? 'rgba(45, 212, 191, 0.08)' : 'rgba(13, 148, 136, 0.10)'
  const skySolid = dark ? '#38bdf8' : '#0284c7'
  const skyTop = dark ? 'rgba(56, 189, 248, 0.60)' : 'rgba(2, 132, 199, 0.56)'
  const skyBot = dark ? 'rgba(56, 189, 248, 0.06)' : 'rgba(2, 132, 199, 0.08)'
  const axisText = dark ? '#9ca3af' : '#64748b'
  const gridLine = dark ? 'rgba(255, 255, 255, 0.07)' : 'rgba(15, 23, 42, 0.065)'

  const num1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  const num0 = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })

  const lenMax = niceCeil(Math.max(0, ...rows.map(r => r.weld_length_m)) * 1.08, 4)
  const partMax = niceCeil(Math.max(0, ...rows.map(r => r.involved_part_count)) * 1.08, 4)

  return {
    animationDuration: 360,
    grid: { left: 48, right: 44, top: monthly ? 14 : 18, bottom: 28 },
    tooltip: {
      trigger: 'axis',
      confine: true,
      axisPointer: { type: 'shadow', shadowStyle: { color: dark ? 'rgba(255,255,255,0.035)' : 'rgba(15,23,42,0.03)' } },
      backgroundColor: dark ? 'rgba(24, 24, 27, 0.96)' : 'rgba(17, 24, 39, 0.94)',
      borderColor: 'rgba(255,255,255,0.08)',
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: '#f8fafc', fontSize: 12 },
      formatter: params => {
        const list = Array.isArray(params) ? params : [params]
        const idx = list[0]?.dataIndex ?? 0
        const row = rows[idx]
        const title = monthly ? formatChineseMonth(row.production_date) : row.production_date
        const dot = (c: string) => `<span style="display:inline-block;width:6px;height:6px;border-radius:99px;background:${c};margin-right:6px;"></span>`
        const hours = `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot('#f59e0b')}焊接时间</span><b style="color:#fff;">${num1.format(row.working_hours)} h</b></div>`
        return `<div style="font-weight:650;margin-bottom:4px;">${title}</div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;color:#e2e8f0;"><span>${dot(tealSolid)}焊接长度</span><b style="color:#fff;">${num1.format(row.weld_length_m)} m</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px;color:#e2e8f0;"><span>${dot(skySolid)}焊接件数</span><b style="color:#fff;">${num0.format(row.involved_part_count)} 件</b></div>`
          + hours
      },
    },
    xAxis: {
      type: 'category',
      data: rows.map(row => row.production_date),
      axisLine: { lineStyle: { color: gridLine } },
      axisTick: { show: false },
      axisLabel: {
        color: axisText,
        fontSize: 12,
        margin: 10,
        formatter: (value: string) => monthly ? `${value.slice(5)}月` : value.slice(5),
      },
    },
    yAxis: [
      {
        type: 'value',
        min: 0,
        max: lenMax,
        interval: lenMax / 4,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { lineStyle: { color: gridLine, type: 'solid' } },
      },
      {
        type: 'value',
        min: 0,
        max: partMax,
        interval: partMax / 4,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: axisText, fontSize: 12, formatter: (v: number) => num0.format(v) },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '焊接长度',
        type: 'bar',
        yAxisIndex: 0,
        data: rows.map(row => row.weld_length_m),
        barMaxWidth: monthly ? 18 : 24,
        barGap: '20%',
        itemStyle: {
          borderRadius: [4, 4, 0, 0],
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: tealTop }, { offset: 1, color: tealBot }],
          },
        },
      },
      {
        name: '焊接件数',
        type: 'bar',
        yAxisIndex: 1,
        data: rows.map(row => row.involved_part_count),
        barMaxWidth: monthly ? 18 : 24,
        itemStyle: {
          borderRadius: [4, 4, 0, 0],
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: skyTop }, { offset: 1, color: skyBot }],
          },
        },
      },
    ],
  }
}

export function weldingProcessOption(
  rows: ReturnType<typeof weldingProcessRows>,
  colors: string[],
  cardColor = '#ffffff',
): EChartsOption {
  const num1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  return {
    color: colors,
    tooltip: {
      trigger: 'item',
      confine: true,
      backgroundColor: 'rgba(17, 24, 39, 0.94)',
      borderColor: 'rgba(255,255,255,0.08)',
      borderWidth: 1,
      textStyle: { color: '#f8fafc', fontSize: 12 },
      formatter: params => {
        const item = Array.isArray(params) ? params[0] : params
        const val = typeof item.value === 'number' ? num1.format(item.value) : String(item.value ?? '—')
        return `${item.marker}${item.name}　<b>${val} m</b>（${item.percent ?? 0}%）`
      },
    },
    series: [{
      type: 'pie',
      radius: ['68%', '93%'],
      padAngle: 1.5,
      itemStyle: { borderColor: cardColor, borderWidth: 1.5 },
      label: { show: false },
      emphasis: { scale: true, scaleSize: 4, label: { show: false } },
      data: rows
        .filter(row => row.length !== null && row.length > 0)
        .map(row => ({ name: row.name, value: row.length! })),
    }],
  }
}
