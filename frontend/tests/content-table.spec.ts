// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { afterEach, test, vi } from 'vitest'
import { h } from 'vue'
import type { DirectiveBinding } from 'vue'
import { contentFit, contentTable, contentWidthUnits, distributeColumnWidths, tableColumnWeight } from '../src/directives/contentTable.ts'

const hosts: HTMLDivElement[] = []
afterEach(() => { for (const host of hosts.splice(0)) host.remove() })

function cell(text: string, alignment = '', span = 1, header = false) {
  const element = document.createElement(header ? 'th' : 'td')
  element.textContent = text
  element.colSpan = span
  element.style.padding = '0'
  if (alignment) element.dataset.contentAlign = alignment
  return element
}

function tableFixture(headers: HTMLTableCellElement[], body: HTMLTableCellElement[][], options: {
  width?: number; alignments?: string; totals?: HTMLTableCellElement[];
} = {}) {
  const host = document.createElement('div')
  const geometry = { width: options.width ?? 0 }
  Object.defineProperty(host, 'clientWidth', { get: () => geometry.width })
  document.body.append(host)
  hosts.push(host)
  const table = document.createElement('table')
  host.append(table)
  table.createTHead().insertRow().append(...headers)
  const rows = table.createTBody()
  for (const row of body) rows.insertRow().append(...row)
  if (options.totals) table.createTFoot().insertRow().append(...options.totals)
  if (options.alignments) table.dataset.contentColumns = options.alignments
  const vnode = { ...h('table'), el: table, transition: null, target: null }
  const binding = (value?: boolean, oldValue?: boolean): DirectiveBinding<boolean | undefined> => ({
    value, oldValue, instance: null, modifiers: {}, dir: contentTable,
  })
  return {
    table, geometry,
    mount(value?: boolean) { contentTable.mounted?.(table, binding(value), vnode, null) },
    update(value?: boolean, oldValue?: boolean) { contentTable.updated?.(table, binding(value, oldValue), vnode, vnode) },
    unmount() { contentTable.beforeUnmount?.(table, binding(), vnode, null) },
  }
}

test('report, welding, dispatch and settings columns share compact and flexible width rules', () => {
  for (const label of ['序号', '工程号', '船号', '分段名', '任务数', '长度(m)', '切割时长', '累计作业用时(h)', '源表速度(mm/min)', '参与工件数', '操作', '焊接类型', '状态', '版本', '魔盒UUID', '工件流水号', '机器人', '输入 token', '日期', '月份', '年月', '统计周期', '报告周期', '任务开始', '生成时间', '下次执行', '设备']) {
    assert.equal(tableColumnWeight(label), 0, label)
  }
  for (const label of ['程序号', '项目名称', '报告名称', '文件名', '工人姓名', '配置项', '模型']) {
    assert.equal(tableColumnWeight(label), 1, label)
  }
  for (const label of ['备注', '可能原因', '失败原因', '数据核查提示', '结果', '路径']) assert.equal(tableColumnWeight(label), 3, label)
  assert.equal(tableColumnWeight('收件人', 'right'), 0, 'recipient counts remain numeric')
  assert.equal(tableColumnWeight('操作', 'actions'), 0)
  assert.equal(tableColumnWeight(''), 0)
  assert.equal(contentWidthUnits('程序号', ['OP-027']), 10)
  assert.equal(contentWidthUnits('程序号', ['OP']), 10, 'the header itself still reserves its measured width')
  assert.ok(contentWidthUnits('程序号', ['LONG-PROGRAM-CODE-12345']) > 10)
  assert.equal(tableColumnWeight('程序号', 'left', ['OP-027', 'OP-025']), 0)
  assert.equal(tableColumnWeight('程序号', 'left', []), 0)
  assert.equal(tableColumnWeight('程序号', 'left', ['LONG-PROGRAM-CODE-12345']), 1)
  assert.equal(tableColumnWeight('文件名', 'left', ['a.nc']), 0)
  assert.equal(tableColumnWeight('文件名', 'left', ['section-a-long-file.nc']), 1)
})

test('short numbers, empty fields and timestamps shrink to their content, not fixed proportions', () => {
  assert.equal(contentFit('序号', ['1', '100']), 'compact')
  assert.equal(contentFit('工程号', ['--', '—']), 'compact')
  assert.equal(contentFit('电耗 kWh', ['31.166', '--']), 'compact')
  assert.equal(contentFit('任务开始', ['2026-09-03 12:45:28']), 'compact')
  for (const label of ['月份', '年月', '统计周期']) assert.equal(contentFit(label, ['2026年10月至2026年12月']), 'compact')
  assert.equal(contentFit('人', ['张三2026-09-03 12:45']), 'compact')
  assert.equal(contentFit('程序号', ['A_10.0023.slp-PK-406PS23']), 'text')
  assert.equal(contentFit('错误', ['错误原因比较长时应该允许换行而不是裁剪掉']), 'text')
})

test('new rows reclassify a column; summary rows cannot distort sizing', () => {
  const header = cell('工程号', '', 1, true)
  const row = cell('--')
  const summary = [cell('跨列汇总不应该影响单列'), cell('100', '', 2)]
  const fixture = tableFixture([header], [[row], summary])
  fixture.mount()
  assert.equal(header.dataset.contentFit, 'compact')
  assert.ok(fixture.table.classList.contains('content-table'))
  row.textContent = 'new-long-project-code-12345'
  fixture.update()
  assert.equal(header.dataset.contentFit, 'text')
  assert.equal(row.dataset.contentFit, 'text')
  assert.deepEqual(Object.keys(summary[0].dataset), [])
})

test('intrinsic widths use every heading and keep program columns naturally wider', () => {
  const columns: Array<[string, string[]]> = [
    ['序号', ['1', '10']],
    ['工程号', ['--']],
    ['船号', ['--']],
    ['分段名', ['--']],
    ['程序号', ['A_10.00004.nrp2-S201C100A004']],
    ['切割长度', ['161.248']],
    ['坡口长度', ['0']],
    ['切割时长', ['00:33:10']],
    ['时间', ['2026-09-08 01:51']],
    ['待确认', ['待确认']],
    ['备注', ['--']],
  ]
  const units = columns.map(([label, values]) => contentWidthUnits(label, values))
  const programIndex = columns.findIndex(([label]) => label === '程序号')
  const programShare = units[programIndex] / units.reduce((sum, value) => sum + value, 0)

  assert.ok(programShare > 0.15)
  assert.ok(programShare < 0.3)
  assert.ok(units[programIndex] > units[columns.findIndex(([label]) => label === '切割长度')])
})

test('native tables preserve numeric widths and allocate remaining space to text columns', () => {
  const headers = ['名称', '切割时长', '电耗 kWh'].map(label => cell(label, '', 1, true))
  const rows = ['生产任务名称', '00:00:00', '--'].map(value => cell(value))
  const fixture = tableFixture(headers, [rows], { width: 900 })
  fixture.mount()
  assert.ok(headers.every(header => header.dataset.contentFit === 'compact'))
  assert.ok(rows.every(item => item.dataset.contentFit === 'compact'))
  assert.equal(fixture.table.style.getPropertyValue('--content-table-min-width'), '900px')
  assert.equal(fixture.table.firstElementChild?.tagName, 'COLGROUP')
  const columns = [...fixture.table.querySelectorAll<HTMLTableColElement>('colgroup > col')]
  assert.equal(columns.length, 3)
  const widths = columns.map(column => Number.parseFloat(column.style.width))
  assert.ok(Math.abs(widths.reduce((sum, width) => sum + width, 0) - 900) < 0.02)
  assert.ok(widths[0] > widths[2])

  const units = [contentWidthUnits('名称', ['生产任务名称']), contentWidthUnits('切割时长', ['00:00:00']), contentWidthUnits('电耗 kWh', ['--'])]
  const tracks = distributeColumnWidths(units, 900, [1, 0, 0])
  const additions = tracks.widths.map((width, index) => width - tracks.intrinsicWidths[index])
  assert.ok(additions[0] > 0)
  assert.deepEqual(additions.slice(1), [0, 0])
  assert.equal(widths[1], tracks.intrinsicWidths[1])
  assert.equal(widths[2], tracks.intrinsicWidths[2])
  const weighted = distributeColumnWidths([10, 10, 10], 900, [0, 1, 3])
  assert.equal(weighted.widths[0], weighted.intrinsicWidths[0])
  assert.equal(weighted.widths[2] - weighted.intrinsicWidths[2], 3 * (weighted.widths[1] - weighted.intrinsicWidths[1]))
  const overflow = distributeColumnWidths([100, 100], 900, [0, 1])
  assert.deepEqual(overflow.widths, overflow.intrinsicWidths)
})

test('symmetric track padding follows allocated width on headers, data and totals and clears stale padding', () => {
  const headers = ['名称', '说明', '数量', '状态', '操作', '别名'].map(label => cell(label, '', 1, true))
  const cells = ['甲', '说明文本', '0', '完成', '编辑', '--'].map(value => cell(value))
  const totals = ['汇总', '--', '100', '--', '--', '—'].map(value => cell(value))
  const empty = cell('暂无数据', '', headers.length)
  const fixture = tableFixture(headers, [cells, [empty]], { width: 1200, alignments: 'left left right center actions left', totals })
  for (const item of [...headers, ...cells, ...totals, empty]) item.style.setProperty('--content-extra-pad', '999px')
  const padding = (row: HTMLTableCellElement[]) => row.map(item => item.style.getPropertyValue('--content-extra-pad'))

  fixture.mount()
  for (const row of [headers, cells, totals]) assert.deepEqual(padding(row), ['66px', '215px', '0px', '0px', '0px', '0px'])
  assert.deepEqual(headers.map(item => item.dataset.contentAlign), ['left', 'left', 'right', 'center', 'center', 'left'])
  assert.equal(empty.style.getPropertyValue('--content-extra-pad'), '999px', 'merged empty rows must not be treated as a column')

  cells[5].textContent = '0'
  fixture.update()
  assert.equal(padding(headers)[5], '66px', 'zero is valid data, not a missing-value placeholder')
  assert.equal(padding(cells)[5], '66px')
  assert.equal(padding(totals)[5], '66px')

  fixture.geometry.width = 600
  fixture.update()
  for (const row of [headers, cells, totals]) assert.deepEqual(padding(row), ['6px', '35px', '0px', '0px', '0px', '6px'])

  for (const item of [...cells, ...totals]) item.textContent = '--'
  fixture.update()
  for (const row of [headers, cells, totals]) assert.deepEqual(padding(row), headers.map(() => '0px'))
})

test('cached tables disconnect and restore exactly one ResizeObserver', () => {
  const observers: { connected: boolean }[] = []
  vi.stubGlobal('ResizeObserver', class {
    connected = false
    constructor() { observers.push(this) }
    observe() { this.connected = true }
    disconnect() { this.connected = false }
  })
  const fixture = tableFixture([], [], { width: 800 })
  const active = () => observers.filter(observer => observer.connected).length
  fixture.mount(true)
  assert.equal(active(), 1)
  fixture.update(true, true)
  assert.equal(active(), 1)
  fixture.update(false, true)
  assert.equal(active(), 0)
  fixture.update(true, false)
  assert.equal(active(), 1)
  fixture.unmount()
  assert.equal(active(), 0)
})

test('explicit field alignment reaches headings, placeholders and totals with safe hover text', () => {
  const headers = [cell('船号'), cell('切割时长', 'right'), cell('状态', 'center'), cell('操作', 'center')]
  headers[3].dataset.contentAction = 'true'
  const cells = [cell('00123456'), cell('--'), cell('已完成'), cell('编辑')]
  cells[0].title = '现有的完整船号说明'
  const totals = [cell('汇总'), cell('12345:59:59'), cell('--'), cell('--')]
  const empty = cell('暂无数据', '', 4)
  const fixture = tableFixture(headers, [cells, [empty]], { alignments: 'left right center actions', totals })
  fixture.mount()
  for (const row of [headers, cells, totals]) assert.deepEqual(row.map(c => c.dataset.contentAlign), ['left', 'right', 'center', 'center'])
  assert.equal(cells[3].dataset.contentAction, 'true')
  assert.equal(cells[0].title, '现有的完整船号说明')
  assert.equal(cells[1].title, '--')
  cells[1].textContent = '99999:59:59'
  fixture.update()
  assert.equal(cells[1].title, '99999:59:59')
  assert.equal(totals[1].title, '12345:59:59')
  assert.deepEqual(Object.keys(empty.dataset), [])
})


test('action tracks reserve the complete button group including padding and margins', () => {
  const headers = ['文件名', '程序号', '操作'].map(label => cell(label, '', 1, true))
  const cells = [cell('A'.repeat(40)), cell('B'.repeat(40)), cell('立即执行 编辑 删除')]
  const buttons = document.createElement('span')
  buttons.style.margin = '0 4px'
  vi.spyOn(buttons, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 176, 24))
  cells[2].style.padding = '0 12px'
  cells[2].append(buttons)
  const fixture = tableFixture(headers, [cells], { width: 600, alignments: 'left left actions' })
  fixture.mount()
  const minimumWidth = parseFloat(fixture.table.style.getPropertyValue('--content-table-min-width'))
  assert.ok(minimumWidth >= 864, 'two long identifiers plus the complete action group must fit without clipping')
})
