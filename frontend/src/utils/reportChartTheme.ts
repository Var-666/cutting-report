import { colord } from 'colord'
import { chartLabelSize, type ChartPalette } from '@/theme/reportVariables'

export function createReportChartGrid() {
  return { left: 58, right: 58, bottom: 52, top: 48 }
}

export function trendGradient(color: string, kind: 'bar' | 'area' = 'bar') {
  const tone = colord(color)
  const [top, bottom] = kind === 'bar' ? [0.72, 0.22] : [0.18, 0]
  return {
    type: 'linear' as const, x: 0, y: 0, x2: 0, y2: 1,
    colorStops: [
      { offset: 0, color: tone.alpha(top).toRgbString() },
      { offset: 1, color: tone.alpha(bottom).toRgbString() },
    ],
  }
}

export function chartTooltip(palette: ChartPalette) {
  return {
    confine: true,
    backgroundColor: palette.popoverColor,
    borderColor: palette.borderColor,
    borderWidth: 1,
    borderRadius: 8,
    padding: [8, 12],
    textStyle: { color: palette.textColor1, fontSize: chartLabelSize, fontFamily: palette.fontFamily, lineHeight: 20 },
    extraCssText: 'font-variant-numeric:tabular-nums;box-shadow:0 4px 16px rgba(15,23,42,.12);',
  }
}

export function productionTrendTheme(palette: ChartPalette) {
  const { axisColor, gridColor } = palette
  return {
    gridColor,
    axisLabel: { color: axisColor, fontSize: chartLabelSize, fontFamily: palette.fontFamily },
    grid: { left: 48, right: 44, top: 18, bottom: 28 },
    tooltip: {
      ...chartTooltip(palette),
      trigger: 'axis' as const,
      axisPointer: {
        type: 'line' as const,
        lineStyle: { color: colord(axisColor).alpha(0.4).toRgbString(), type: 'dashed' as const },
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
