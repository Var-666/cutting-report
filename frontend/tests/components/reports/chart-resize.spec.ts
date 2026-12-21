// @vitest-environment jsdom
import { expect, test } from 'vitest'
import { init, use } from 'echarts/core'
import { SVGRenderer } from 'echarts/renderers'
import { resizeChart } from '@/composables/useReportChartResize'

use([SVGRenderer])

test('图表按观察到的内容区重绘，忽略侧栏切换时的零尺寸并在恢复后更新', () => {
  const host = document.createElement('div')
  const chart = init(host, undefined, { renderer: 'svg', width: 144, height: 144 })
  const resize = (width: number, height: number) => {
    resizeChart(chart, {
      target: host, contentRect: new DOMRect(0, 0, width, height),
      borderBoxSize: [], contentBoxSize: [], devicePixelContentBoxSize: [],
    })
    return [chart.getWidth(), chart.getHeight()]
  }
  try {
    expect(resize(133.7, 133.7)).toEqual([134, 134])
    expect(resize(0, 134)).toEqual([134, 134])
    expect(resize(144, 0)).toEqual([134, 134])
    expect(resize(144, 144)).toEqual([144, 144])
  } finally {
    chart.dispose()
  }
})
