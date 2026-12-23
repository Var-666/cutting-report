import { expect, test } from 'vitest'
import { trendAxisMax } from '@/utils/reportChartTheme'

test('短时长保留小数刻度，少量工件按整数分格', () => {
  expect(trendAxisMax(1.6) / 4).toBe(0.4)
  expect(trendAxisMax(1.6, 'count') / 4).toBe(1)
  for (const count of [0, 1, 2, 5, 9, 126]) {
    const step = trendAxisMax(count, 'count') / 4
    expect(Number.isInteger(step)).toBe(true)
    expect(step).toBeGreaterThan(0)
    expect(step * 4).toBeGreaterThanOrEqual(count)
  }
})
