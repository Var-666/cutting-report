import { chartLabelSize, type ChartPalette } from '@/theme/reportVariables'

export function createReportChartGrid() {
  return { left: 58, right: 58, bottom: 52, top: 48 }
}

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

export function productionTrendTheme(palette: ChartPalette) {
  const dark = isDarkColor(palette.cardColor)
  return {
    dark,
    axisColor: dark ? '#b8bcc6' : '#525866',
    gridColor: dark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(15, 23, 42, 0.075)',
    grid: { left: 48, right: 44, top: 18, bottom: 28 },
    tooltip: {
      trigger: 'axis' as const,
      confine: true,
      backgroundColor: palette.popoverColor,
      borderColor: palette.borderColor,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: palette.textColor1, fontSize: chartLabelSize, fontFamily: palette.fontFamily },
      axisPointer: {
        type: 'line' as const,
        lineStyle: { color: dark ? 'rgba(255,255,255,0.25)' : 'rgba(15,23,42,0.18)', type: 'dashed' as const },
      },
    },
  }
}

// 两侧坐标轴各分四格，件数刻度只能使用整数。
export function trendAxisMax(value: number, unit: 'measurement' | 'count' = 'measurement') {
  if (!Number.isFinite(value) || value <= 0) return 4
  const raw = value / 4
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(n => n >= raw / magnitude) ?? 10
  const interval = step * magnitude
  return 4 * (unit === 'count' ? Math.ceil(interval) : interval)
}
