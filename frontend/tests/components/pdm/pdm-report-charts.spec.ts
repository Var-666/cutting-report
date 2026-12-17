// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useThemeStore } from '@/store/modules/theme'
import { createPdmFilters } from '@/utils/pdmFilters'
import { pdmCompletionChartOption, pdmDetailCharts } from '@/utils/pdmReport'
import { renderedDocument, table } from './pdm-test-data'
import PdmChartTable from '@/components/pdm/PdmChartTable.vue'
import { renderComponent } from '../../fixtures/vue-component-helpers.mjs'

type CompletionChart = {
  xAxis: { name: string; data: string[]; axisLabel: { formatter: (value: string) => string } }
  yAxis: { min: number; max: number }
  series: { name: string; data: (number | null)[]; label: { position: string; formatter: (item: { value: number | null }) => string } }[]
}

test('type charts use category subtotal rates, omit the grand total and keep missing rates distinct from zero', () => {
  const value = table(true)
  value.rows = [
    { ...value.rows[0], total: 1, completed: 1, on_time: 1, total_rate: 100, on_time_rate: 100 },
    { ...value.rows[0], group_id: 'f2', total: 9, completed: 0, on_time: 0, total_rate: 0, on_time_rate: 0 },
    { ...value.rows[1], total: 10, completed: 1, on_time: 1, total_rate: 10, on_time_rate: 10 },
    { ...value.rows[1], category: '设备完工资料', total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null },
  ]
  const option = pdmCompletionChartOption(value, { onTime: '#008800', total: '#0066cc', text: '#222', border: '#ddd', divider: '#eee' }) as CompletionChart
  assert.deepEqual(option.xAxis.data, ['技术协议-按设备计', '设备完工资料'])
  assert.equal(option.yAxis.min, 0); assert.equal(option.yAxis.max, 100)
  assert.deepEqual(option.series.map(series => series.name), ['按时完成率', '总完成率'])
  assert.deepEqual(option.series.map(series => series.data), [[10, null], [10, null]])
  for (const { label } of option.series) {
    assert.equal(label.position, 'top')
    assert.equal(label.formatter({ value: 12.345 }), '12.35%')
    assert.equal(label.formatter({ value: 0 }), '0.00%')
    assert.equal(label.formatter({ value: null }), '')
  }
  assert.equal(option.xAxis.axisLabel.formatter('技术协议-按设备计'), '技术协议\n按设备计')
  assert.equal(option.xAxis.axisLabel.formatter('船东退审图'), '船东退\n审图')
  assert.deepEqual((pdmCompletionChartOption(table(), { onTime: '', total: '', text: '', border: '', divider: '' }) as CompletionChart).xAxis.data, ['技术协议-按设备计'])
})

test('detail charts use each category profession or project rates without subtotal bars', async () => {
  setActivePinia(createPinia())
  useThemeStore().setThemeScheme('light')
  for (const group of ['专业', '项目']) {
    const value = table(true); value.group_label = group
    value.rows = [
      { ...value.rows[0], group_name: group === '专业' ? '总体' : '项目一', on_time_rate: 0, total_rate: 25 },
      { ...value.rows[0], group_id: 'f2', group_name: group === '专业' ? '船体' : '项目二', on_time_rate: null, total_rate: null },
      value.rows[1],
      { ...value.rows[0], category: '设备工作资料', group_name: '空数据', total: 0, on_time_rate: null, total_rate: null },
      { ...value.rows[1], category: '设备工作资料', total: 0, on_time_rate: null, total_rate: null },
    ]
    const charts = pdmDetailCharts(value)
    assert.deepEqual(charts.map(chart => chart.title), ['技术协议-按设备计', '设备工作资料'])
    const option = pdmCompletionChartOption(charts[0], { onTime: '', total: '', text: '', border: '', divider: '' }, true) as CompletionChart
    assert.equal(option.xAxis.name, group)
    assert.deepEqual(option.xAxis.data, value.rows.slice(0, 2).map(row => row.group_name))
    assert.deepEqual(option.series.map(series => series.data), [[0, null], [25, null]])
    assert.equal(option.xAxis.axisLabel.formatter('很长的模拟项目名称'), '很长的模拟项目名…')
    const html = await renderComponent(PdmChartTable, { panel: { table: value, filters: createPdmFilters() }, loading: false })
    assert.equal((html.match(/class="pdm-chart-table__chart pdm-chart-table__group"/g) || []).length, 2)
    assert.doesNotMatch(html, /<table\b/)
    assert.equal([...renderedDocument(html).querySelectorAll('[aria-label]')].filter(element =>
      element.getAttribute('aria-label')?.endsWith(`，按${group}分布`)).length, 4)
    assert.ok(html.includes('当前条件下暂无可统计文档'))
  }
})
