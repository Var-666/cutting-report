// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import type { DataTableBaseColumn } from 'naive-ui'
import { NDataTable, NPagination } from 'naive-ui'
import { afterEach, expect, test, vi } from 'vitest'
import { h, ref } from 'vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import WeldingTable from '@/components/welding/WeldingTable.vue'
import type { WeldingJobRow } from '@/types/welding'

enableAutoUnmount(afterEach)

const columns = [
  { key: 'c0', title: '任务', width: 160, align: 'left' },
  { key: 'c1', title: '长度', width: 120, align: 'right' },
] as const
const rowKey = (row: { id: number }) => row.id

test('the table renders escaped values, an operable header, summary and empty rows', async () => {
  const wrapper = mount(AppReportTable<{ id: number; program: string; length: number }>, {
    props: { columns, rowKey, autoFit: false, paginate: false, summary: true,
      items: [{ id: 1, program: '<script>bad</script>', length: 12 }] },
    slots: {
      'header-c0': () => h('input', { type: 'checkbox', 'aria-label': '选择当前页' }),
      c0: ({ row }) => row.program, c1: ({ row }) => String(row.length),
      'summary-c0': () => '汇总', 'summary-c1': () => '12', empty: () => '当前无任务',
    },
  })
  expect(wrapper.get<HTMLInputElement>('input[aria-label="选择当前页"]').element.type).toBe('checkbox')
  await wrapper.get('input').setValue(true)
  expect(wrapper.get('input').element.checked).toBe(true)
  expect(wrapper.get('tbody').text()).toContain('<script>bad</script>')
  expect(wrapper.find('script').exists()).toBe(false)
  expect(wrapper.get('tbody').text()).toContain('汇总')
  expect(wrapper.getComponent(NDataTable).props('columns')?.map(column => column.titleAlign)).toEqual(['left', 'right'])
  await wrapper.setProps({ items: [] })
  expect(wrapper.text()).toContain('当前无任务')
})

test('one accessible pager forwards page changes using ten rows and locks during reads', async () => {
  const wrapper = mount(AppReportTable<{ id: number }>, {
    props: { columns, rowKey, autoFit: false, total: 100, page: 2 },
  })
  expect(wrapper.findAllComponents(NPagination)).toHaveLength(1)
  expect(wrapper.get('button[aria-current="page"]').attributes('aria-label')).toBe('第 2 页')
  expect(wrapper.getComponent(NPagination).props('pageSize')).toBe(10)
  expect(wrapper.getComponent(NPagination).props('showSizePicker')).toBe(false)
  await wrapper.get('button[aria-label="第 3 页"]').trigger('click')
  expect(wrapper.emitted('page')).toEqual([[3]])
  await wrapper.setProps({ loading: true })
  expect(wrapper.attributes('aria-busy')).toBe('true')
  expect(wrapper.get<HTMLButtonElement>('button[aria-label="第 3 页"]').element.disabled).toBe(true)
  await wrapper.get('button[aria-label="第 3 页"]').trigger('click')
  expect(wrapper.emitted('page')).toEqual([[3]])
})

test('explicit column widths and height controls survive empty and long-valued pages', async () => {
  const fixed = [{ key: 'c0', title: '姓名', width: 96, align: 'left' },
    { key: 'c1', title: '文件名', minWidth: 220, align: 'left' },
    { key: 'c2', title: '状态', width: 104, align: 'center' }] as const
  const wrapper = mount(AppReportTable<{ id: number; file: string }>, {
    props: { columns: fixed, rowKey, autoFit: false, paginate: false },
    slots: { c1: ({ row }) => row.file },
  })
  const table = wrapper.getComponent(NDataTable)
  for (const items of [[], [{ id: 1, file: 'a.nc' }], [{ id: 2, file: '文件'.repeat(100) }]]) {
    await wrapper.setProps({ items })
    expect(table.props('tableLayout')).toBe('fixed')
    expect(table.props('scrollX')).toBe(420)
    expect(table.props('columns')?.map(column => [column.width, column.minWidth, column.titleAlign]))
      .toEqual([[96, undefined, 'left'], [undefined, 220, 'left'], [104, undefined, 'center']])
  }
  expect(table.props('maxHeight')).toBe(540)
  await wrapper.setProps({ maxHeight: 330 })
  expect(table.props('maxHeight')).toBe(330)
  await wrapper.setProps({ maxHeight: null })
  expect(table.props('maxHeight')).toBeUndefined()
  await wrapper.setProps({ items: [], flexHeight: true })
  expect(table.props('flexHeight')).toBe(true)
  expect(table.props('maxHeight')).toBeUndefined()
})

test('fitting caps text, reserves controls and preserves user resizing across updates', async () => {
  let observer: { notify: () => void; disconnect: () => void } | undefined
  let availableWidth = 0
  vi.stubGlobal('ResizeObserver', class {
    disconnect = vi.fn()
    constructor(readonly notify: () => void) {}
    observe(element: Element) { if (element.getAttribute('role') === 'group') observer = this }
  })
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockImplementation(() => availableWidth)
  const originalStyle = window.getComputedStyle
  vi.spyOn(window, 'getComputedStyle').mockImplementation((element, ...args) => {
    const style = originalStyle(element, ...args)
    if (!element.matches('th,td')) return style
    return Object.assign(style, { paddingLeft: '14px', paddingRight: '14px' })
  })
  let measures = new Map([['完整文件名', 900], ['完整汇总内容', 320], ['设置并派发', 520], ['故障详情'.repeat(150), 2000]])
  const originalRect = Element.prototype.getBoundingClientRect
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const rect = originalRect.call(this)
    const text = this.textContent?.trim()
    return text && this.matches('span') ? new DOMRect(rect.x, rect.y, measures.get(text) ?? 0, rect.height) : rect
  })
  const send = vi.fn()
  const fixed: DataTableBaseColumn<{ id: number; warning?: boolean }>[] = [{ key: 'c0', title: '文件名', width: 1000 },
    { key: 'c1', title: '汇总', width: 600, resizable: false },
    { key: 'c2', title: '操作', ellipsis: false }]
  const wrapper = mount(AppReportTable<{ id: number; warning?: boolean }>, {
    props: { columns: fixed, rowKey, paginate: false, summary: true,
      items: [{ id: 1 }, { id: 2, warning: true }] },
    slots: {
      c0: () => h('strong', '完整文件名'), c1: () => '',
      c2: ({ row }) => row.warning ? '故障详情'.repeat(150) : h('button', { onClick: send }, '设置并派发'),
      'summary-c1': () => '完整汇总内容',
    },
  })
  const table = wrapper.getComponent(NDataTable)
  const columns = () => {
    const current = table.props('columns')
    assert.ok(current)
    return current
  }
  const widths = () => columns().map(column => column.width)
  await flushPromises()
  expect(widths()).toEqual([360, 350, 550])
  expect(table.props('scrollX')).toBe(1260)
  const [file, summary, actions] = columns()
  expect(file).toMatchObject({ resizable: true, ellipsis: { tooltip: expect.any(Object) } })
  expect(summary.resizable).toBe(false)
  expect(actions).toMatchObject({ resizable: true, ellipsis: false, minWidth: 550 })
  expect(fixed[0].resizable).toBeUndefined()
  expect(wrapper.findAll('[title]').some(item => item.attributes('title') === '故障详情'.repeat(150))).toBe(true)
  await wrapper.get('button').trigger('click')
  expect(send).toHaveBeenCalledOnce()

  const resize = (label: string) => wrapper.get(`[role="separator"][aria-label="调整${label}列宽"]`)
  expect(resize('文件名').attributes('tabindex')).toBe('0')
  expect(wrapper.find('[aria-label="调整汇总列宽"]').exists()).toBe(false)
  await resize('文件名').trigger('keydown', { key: 'ArrowRight' })
  expect(resize('文件名').attributes('aria-valuenow')).toBe('376')
  expect(widths()).toEqual([376, 350, 550])
  await resize('操作').trigger('keydown', { key: 'ArrowLeft' })
  expect(widths()[2]).toBe(550)

  // Drive the public Naive table resize event with deterministic jsdom geometry.
  table.vm.$emit('unstable-column-resize', 630, 630, file)
  measures = new Map([['完整文件名', 20], ['完整汇总内容', 40], ['设置并派发', 30]])
  await wrapper.setProps({ items: [{ id: 3 }] })
  await flushPromises()
  expect(widths()).toEqual([630, 70, 60])
  await wrapper.setProps({ loading: true })
  expect(resize('文件名').attributes('tabindex')).toBe('-1')
  measures.clear()
  assert.ok(observer)
  observer.notify()
  await flushPromises()
  expect(widths()).toEqual([630, 70, 60])

  measures = new Map([['文件名', 32], ['汇总', 24], ['操作', 24]])
  await wrapper.setProps({ items: [], loading: false })
  await flushPromises()
  expect(widths()).toEqual([630, 54, 54])
  table.vm.$emit('unstable-column-resize', 180, 180, columns()[2])
  availableWidth = 1202
  observer.notify()
  await flushPromises()
  expect(widths()).toEqual([630, 390, 180])
  expect(table.props('scrollX')).toBe(1200)
  wrapper.unmount()
  expect(observer.disconnect).toHaveBeenCalledOnce()
})

test('only changed cell content needs a new intrinsic width measurement', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  const getStyle = window.getComputedStyle
  vi.spyOn(window, 'getComputedStyle').mockImplementation((element, pseudo) => {
    const style = getStyle(element, pseudo)
    return element.matches('td,th') ? Object.assign(style, { paddingLeft: '10px', paddingRight: '10px' }) : style
  })
  const label = ref('short')
  const measured: string[] = []
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    if (this.textContent === label.value) measured.push(label.value)
    return new DOMRect(0, 0, this.textContent === 'longer label' ? 240 : 70, 20)
  })
  const wrapper = mount(AppReportTable<{ id: number }>, {
    props: { items: [{ id: 1 }], rowKey, columns: [{ key: 'c0', title: 'name' }], total: 1 },
    slots: { c0: () => label.value },
  })
  await flushPromises()
  expect(measured).toContain('short')
  measured.length = 0
  await wrapper.setProps({ total: 100 })
  await wrapper.setProps({ loading: true })
  await wrapper.setProps({ loading: false })
  await flushPromises()
  expect(measured).toHaveLength(0)
  label.value = 'longer label'
  await flushPromises()
  expect(measured).toContain(label.value)
  expect(wrapper.getComponent(NDataTable).props('scrollX')).toBeGreaterThanOrEqual(240)
})

test('the weld job table preserves production columns, source values and pagination', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  const station = (device_no: number) => ({ device_no, station_no: null, robot_no: null, riser_no: null })
  const row: WeldingJobRow = {
    id: 7, project_status: 'ambiguous', project_no: null, project_name: null, serial_number: '<script>source</script>',
    start_time: null, end_time: null, weld_length_m: null, working_hours: 0, device_no: 0, weld_type_label: '平焊',
    state: null, update_date: null, used_time: null, state_label: '', quality_reasons: [], robot_no: null,
    riser_no: null, welding_seam_no: null, weld_task_serial_number: null, weld_type: null, weld_speed: null,
    weld_lenght: null, wrap_angle_lenght: null, additional_wrap_length_m: null,
    stations: [station(0), station(0), station(2)],
  }
  const wrapper = mount(WeldingTable, { props: { items: [row], total: 21 } })
  const table = wrapper.getComponent(NDataTable)
  expect(table.props('rowKey')?.(row)).toBe(7)
  expect(table.props('maxHeight')).toBeUndefined()
  const columns = table.props('columns')
  assert.ok(columns)
  expect(wrapper.findAll('thead th').map(header => header.text())).toEqual([
    '项目号', '项目名称', '工件流水号', '开始时间', '结束时间', '焊接长度(m)', '焊接时间(h)', '设备号', '焊接类型',
  ])
  expect(columns[0].fixed).toBe('left')
  expect(columns.map(column => column.titleAlign)).toEqual(['left', 'left', 'left', 'left', 'left', 'right', 'right', 'left', 'center'])
  expect(columns.every(column => Number(column.width ?? column.minWidth) > 0)).toBe(true)
  expect(wrapper.findAll('tbody td').map(cell => cell.text())).toEqual([
    '归属待核实', '—', '<script>source</script>', '未记录', '未记录', '未记录', '0.00', '0、2', '平焊',
  ])
  expect(wrapper.find('script').exists()).toBe(false)
  expect(wrapper.getComponent(NPagination).props('pageSize')).toBe(10)
  const secondPage = wrapper.get<HTMLButtonElement>('button[aria-label="第 2 页"]')
  await secondPage.trigger('click')
  expect(wrapper.emitted('page')).toEqual([[2]])
  await wrapper.setProps({ loading: true })
  expect(secondPage.element.disabled).toBe(true)
})
