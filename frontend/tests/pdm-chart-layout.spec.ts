import assert from 'node:assert/strict'
import { test } from 'vitest'
import { init, use } from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import { pdmCompletionChartOption } from '../src/utils/pdmReport'
import { table } from './pdm-test-data'

test('type and detail chart axis titles and labels remain inside the SVG viewport', () => {
  use([BarChart, GridComponent, LegendComponent, TooltipComponent, SVGRenderer])
  const categories = [
    ['技术协议-按设备计', '技术协议-按协议计', '设备认可图', '设备工作资料', '设备完工资料'],
    ['预审图', '送审图', '船东退审图', '船检退审图', 'O版图', '详设下发图', '完工图'],
  ]
  const cases: { labels: string[]; detail: boolean; group: string | null; height: number }[] = categories.map(labels => ({ labels, detail: false, group: null, height: 300 }))
  cases.push({ labels: ['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法'], detail: true, group: '专业', height: 280 },
    { labels: ['一个很长的模拟项目一', '另一个很长的模拟项目二'], detail: true, group: '项目', height: 280 },
    { labels: Array.from({ length: 12 }, (_, index) => `第${index + 1}个模拟项目名称`), detail: true, group: '项目', height: 380 })
  for (const { labels, detail, group, height } of cases) for (const width of [360, 580]) {
    const value = table()
    value.group_label = group
    value.rows = labels.map(category => ({ ...value.rows[0], category, group_name: category }))
    const chart = init(null, undefined, { renderer: 'svg', ssr: true, width, height })
    try {
      chart.setOption({ ...pdmCompletionChartOption(value, { onTime: '#008800', total: '#0066cc', text: '#222', border: '#ddd', divider: '#eee' }, detail), animation: false })
      const textNodes = chart.getZr().storage.getDisplayList(true).filter(node => node.type === 'tspan')
      assert.ok(textNodes.some(node => node.style.text === (group || '类型')))
      for (const node of textNodes) {
        const bounds = node.getBoundingRect().clone()
        if (node.transform) bounds.applyTransform(node.transform)
        assert.ok(bounds.x >= -1 && bounds.y >= -1 && bounds.x + bounds.width <= width + 1 && bounds.y + bounds.height <= height + 1,
          `${node.style.text} is clipped at ${width}px: ${JSON.stringify(bounds)}`)
      }
    } finally { chart.dispose() }
  }
})
