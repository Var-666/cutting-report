// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDatePicker, NSelect } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import WeldingChart from '../src/components/WeldingChart.vue'
import { totals as overviewTotals } from './pdm-test-data'
import PdmCompletionCards from '../src/components/pdm/PdmCompletionCards.vue'
import PdmCompletionChart from '../src/components/pdm/PdmCompletionChart.vue'
import PdmChartTable from '../src/components/pdm/PdmChartTable.vue'
import PdmFilterBar from '../src/components/pdm/PdmFilterBar.vue'
import PdmStatisticsView from '../src/views/PdmStatisticsView.vue'
import { reportCache } from '../src/api/reportCache'
import { createPdmFilters } from '../src/utils/pdmFilters'
import type { PdmStatisticsQuery, PdmSummaryTable } from '../src/api/generated/types.gen'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.useRealTimers()
  reportCache.clear()
  localStorage.clear()
})

test('a shared source failure offers one retry that reloads both statistics requests', async () => {
  const paths: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const path = new URL(String(input), location.origin).pathname
    if (!path.endsWith('/cancel')) paths.push(path)
    return Response.json({ detail: 'PDM unavailable' }, { status: 503 })
  })
  const wrapper = mount(PdmStatisticsView, {
    global: { plugins: [createPinia()], stubs: { PdmCompletionChart: true, WeldingChart: true } },
  })
  await flushPromises()
  expect(wrapper.text().split('PDM unavailable')).toHaveLength(2)
  await wrapper.get('.report-panel-state button').trigger('click')
  await flushPromises()
  expect(paths.filter(path => path.endsWith('/overview'))).toHaveLength(2)
  expect(paths.filter(path => path.endsWith('/report'))).toHaveLength(2)
})

test('project choices remain available during dependent option loading without allowing an unvalidated query', async () => {
  const wrapper = mount(PdmFilterBar, {
    props: { modelValue: createPdmFilters(), kind: 'equipment', status: 'loading', busy: false,
      projects: [{ value: 'p1', label: '项目一' }] },
  })
  function control(label: string) {
    const select = wrapper.findAllComponents(NSelect).find(item => item.props('inputProps')?.['aria-label'] === label)
    if (!select) throw new Error(`Missing ${label}`)
    return select
  }
  expect(control('设备资料项目').props('disabled')).toBe(false)
  expect(control('设备资料项目').props('options')).toEqual([{ value: 'p1', label: '项目一' }])
  expect(control('设备资料专业').props('disabled')).toBe(true)
  expect(control('设备资料专业').props('loading')).toBe(false)
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
  await wrapper.setProps({ busy: true })
  expect(control('设备资料项目').props('loading')).toBe(false)
  expect(control('设备资料专业').props('loading')).toBe(true)
  await wrapper.setProps({ busy: false, status: 'error', error: '查询失败' })
  expect(control('设备资料项目').props('disabled')).toBe(false)
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
  await wrapper.setProps({ status: 'ready', options: { equipment: { projects: [{ value: 'p1', label: '项目一' }] } } })
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
})

function report(body: PdmStatisticsQuery, total: number, refreshing = false) {
  const totals = { total, completed: 2, on_time: 1, total_rate: 200 / total, on_time_rate: 100 / total }
  return {
    start_date: body.start_date, end_date: body.end_date, group_by: 'summary',
    summaries: { equipment: totals, drawing: totals },
    tables: [{
      key: 'equipment:summary', kind: 'equipment', title: '设备资料计划完成汇总表', scope_label: '所有项目',
      rows: [{ category: '技术协议-按设备计', group_id: '', group_name: '', subtotal: false, ...totals }], totals,
    }],
    meta: { report_data: { refreshing } },
  }
}

test('PDM submits selected project, profession and owner, then keeps the result through background refresh', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const requests: PdmStatisticsQuery[] = []
  const overview = { equipment: overviewTotals, drawing: { ...overviewTotals, total_rate: 75 } }
  let fail = true
  let preparingSignal: AbortSignal | null | undefined
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    if (url.includes('/cancel')) return Response.json({})
    if (url.includes('/overview')) return Response.json({ success: true, data: overview })
    if (url.includes('/options')) {
      return Response.json({ success: true, data: {
        projects: [{ value: 'p1', label: '一号项目' }],
        professions: [{ value: 'f1', label: '船体' }],
        responsible_people: [{ value: 'o1', label: '负责人甲' }, { value: 'o2', label: '负责人乙' }],
      } })
    }
    if (!url.includes('/report') || typeof init?.body !== 'string') throw new Error(`Unexpected request ${url}`)
    const body: PdmStatisticsQuery = JSON.parse(init.body)
    requests.push(body)
    if (body.document_kinds.length === 2) return Response.json({ success: true, data: report(body, 4, true) })
    if (body.equipment?.responsible_people?.includes('o2')) {
      preparingSignal = init.signal
      return Response.json({ detail: '准备中' }, { status: 503, headers: { 'X-Report-Error': 'snapshot_refresh_busy' } })
    }
    if (fail) return Response.json({ detail: 'PDM 源暂不可用' }, { status: 502 })
    return Response.json({ success: true, data: report(body, 99) })
  })
  const wrapper = mount(PdmStatisticsView, {
    attachTo: document.body,
    global: { plugins: [createPinia()], stubs: { teleport: true, PdmCompletionChart: true, WeldingChart: true } },
  })
  expect(wrapper.text()).toContain('正在读取当月统计数据')
  await flushPromises()
  const cards = fetch.mock.calls.filter(([url]) => String(url).includes('/overview'))
  expect(cards).toHaveLength(1)
  expect(cards[0][0]).toBe('/api/v1/pdm-statistics/overview')
  expect(cards[0][1]?.body).toBeUndefined()
  expect(wrapper.getComponent(PdmCompletionCards).props('overview')).toEqual(overview)
  const launch = wrapper.findAll('button').find(button => button.attributes('aria-label')?.startsWith('筛选设备资料'))
  if (!launch) throw new Error('Equipment filter button is missing')
  await launch.trigger('click')
  await flushPromises()
  const filter = wrapper.get('form[aria-label="PDM资料筛选"]')
  expect(filter.find('[aria-label="日期依据"]').exists()).toBe(false)
  expect(requests[0].date_basis).toBe('actual')
  async function select(label: string, value: string) {
    const select = wrapper.findAllComponents(NSelect).find(control => control.props('inputProps')?.['aria-label'] === label)
    if (!select) throw new Error(`Filter ${label} is missing`)
    select.vm.$emit('update:value', [value])
    await flushPromises()
  }
  await select('设备资料项目', 'p1')
  await select('设备资料专业', 'f1')
  await select('设备资料负责人', 'o1')
  await filter.trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain('PDM 源暂不可用')
  expect(requests.at(-1)).toMatchObject({
    document_kinds: ['equipment'],
    date_basis: 'actual',
    equipment: { projects: ['p1'], professions: ['f1'], responsible_people: ['o1'] },
  })

  fail = false
  await wrapper.get('form[aria-label="PDM资料筛选"]').trigger('submit')
  await flushPromises()
  expect(requests.filter(request => request.document_kinds.length === 1)).toHaveLength(2)
  expect(wrapper.text()).not.toContain('PDM 源暂不可用')
  expect(wrapper.getComponent(PdmChartTable).props('panel').table.totals.total_rate).toBeCloseTo(200 / 99)
  await vi.advanceTimersByTimeAsync(5000)
  await flushPromises()
  expect(requests.filter(request => request.document_kinds.length === 2)).toHaveLength(2)
  expect(wrapper.getComponent(PdmChartTable).props('panel').table.totals.total_rate).toBeCloseTo(200 / 99)
  wrapper.getComponent(PdmCompletionChart).vm.$emit('open-details')
  await flushPromises()
  const detail = wrapper.get('[aria-label="所有项目 · 全部明细"]')
  const periodQuery = detail.get('form[aria-label="明细时间段筛选"]')
  periodQuery.getComponent(NDatePicker).vm.$emit('update:formatted-value', ['2026-11-01', '2026-11-30'])
  await periodQuery.trigger('submit')
  await flushPromises()
  expect(requests.at(-1)).toMatchObject({
    start_date: '2026-11-01', end_date: '2026-11-30', date_basis: 'actual',
    equipment: { projects: ['p1'], professions: ['f1'], responsible_people: ['o1'] },
  })
  expect(detail.get('table').text()).toContain('2026-11-01 ～ 2026-11-30')
  await detail.get('button[aria-label="close"]').trigger('click')
  await launch.trigger('click')
  await flushPromises()
  const reopened = wrapper.get('form[aria-label="PDM资料筛选"]')
  expect(reopened.text()).toContain('一号项目')
  expect(reopened.text()).toContain('船体')
  expect(reopened.text()).not.toContain('负责人甲')
  await select('设备资料负责人', 'o2')
  await reopened.trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain('后台正在准备统计数据')
  expect(preparingSignal?.aborted).toBe(false)
  const cancel = reopened.findAll('button').find(button => button.text() === '取消')
  if (!cancel) throw new Error('Cancel filter button is missing')
  await cancel.trigger('click')
  await flushPromises()
  expect(preparingSignal?.aborted).toBe(true)
  expect(wrapper.getComponent(PdmChartTable).props('panel').table.totals.total_rate).toBeCloseTo(200 / 99)
  await vi.advanceTimersByTimeAsync(5000)
  expect(requests.filter(request => request.document_kinds.length === 1)).toHaveLength(4)
  wrapper.unmount()
  const calls = fetch.mock.calls.length
  await vi.advanceTimersByTimeAsync(5000)
  expect(fetch.mock.calls).toHaveLength(calls)
})


test('project details support multiple selections and default charts to the first five', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  const totals = { total: 24, completed: 18, on_time: 12, total_rate: 75, on_time_rate: 50 }
  const workTotals = { total: 6, completed: 3, on_time: 1, total_rate: 50, on_time_rate: 16.67 }
  const table: PdmSummaryTable = {
    key: 'equipment:all:project', kind: 'equipment', title: '设备资料计划完成汇总表',
    scope_label: '所有项目－分项目', group_label: '项目',
    totals: { total: 30, completed: 21, on_time: 13, total_rate: 70, on_time_rate: 43.33 },
    rows: [
      ...Array.from({ length: 12 }, (_, index) => ({
        category: '设备认可图', group_id: `p${index}`, group_name: `项目${index + 1}`, subtotal: false,
        total: 2, completed: index % 2 + 1, on_time: 1, total_rate: index % 2 ? 100 : 50, on_time_rate: 50,
      })),
      { category: '设备认可图', group_name: '总计', subtotal: true, ...totals },
      { category: '设备工作资料', group_id: 'p0', group_name: '项目1', subtotal: false, total: 1, completed: 1, on_time: 0, total_rate: 100, on_time_rate: 0 },
      { category: '设备工作资料', group_id: 'p11', group_name: '项目12', subtotal: false, ...workTotals, total: 3, completed: 1, total_rate: 33.33, on_time_rate: 33.33 },
      { category: '设备工作资料', group_name: '总计', subtotal: true, ...workTotals },
    ],
  }
  const wrapper = mount(PdmChartTable, {
    props: { panel: { table, filters: createPdmFilters() }, loading: false },
    attachTo: document.body,
    global: { plugins: [createPinia()], stubs: { teleport: true, WeldingChart: true } },
  })
  const pies = wrapper.findAll('.pdm-completion-pies').flatMap(pie => pie.findAllComponents(WeldingChart))
  expect(pies.map(pie => pie.props('label'))).toEqual([
    '按时完成率 50.00%，按项目分布', '总完成率 70.00%，按项目分布',
    '按时完成率 16.67%，按项目分布', '总完成率 50.00%，按项目分布',
  ])
  expect(pies[1].props('option').series).toMatchObject([{ data: [
    { name: '项目1', value: 1 }, { name: '项目2', value: 2 }, { name: '项目3', value: 1 },
    { name: '项目4', value: 2 }, { name: '项目5', value: 1 },
  ] }])
  expect(pies[1].props('option').tooltip?.valueFormatter?.(2, 1)).toBe('2 份（28.57%）')
  expect(pies[3].props('option').series).toMatchObject([{
    type: 'pie', data: [{ name: '项目1', value: 1 }, { name: '项目12', value: 1 }, { name: '未分配', value: 1 }],
  }])
  const charts = wrapper.findAll('section[aria-label$="图表"]')
  expect(charts.map(chart => chart.get('h5').text())).toEqual(['设备认可图', '设备工作资料'])
  expect(charts.map(chart => chart.findAllComponents(WeldingChart).length)).toEqual([3, 3])
  expect(charts[0].find('.pdm-completion-pies__legend').exists()).toBe(false)
  const bar = charts[0].getComponent(PdmCompletionChart)
  expect(bar.getComponent(WeldingChart).props('option').xAxis).toMatchObject({ data: ['项目1', '项目2', '项目3', '项目4', '项目5'] })
  expect(wrapper.find('input[type="range"]').exists()).toBe(false)
  expect(wrapper.find('table').exists()).toBe(false)
  await bar.trigger('click')
  const dialog = wrapper.get('[aria-label="所有项目－分项目 · 设备认可图 · 完整明细"]')
  expect(dialog.findComponent(PdmCompletionChart).exists()).toBe(false)
  expect(dialog.findComponent(WeldingChart).exists()).toBe(false)
  const details = dialog.get('[aria-label="所有项目－分项目表格滚动区域"]')
  expect(details.classes()).toContain('pdm-summary-wrap--projects')
  expect(details.text()).toContain('项目12')
  expect(details.text()).toContain('总计')
  expect(details.text()).not.toContain('设备工作资料')
  const checkboxes = details.findAll('input[type="checkbox"]')
  expect(checkboxes).toHaveLength(12)
  await checkboxes[0].setValue(true)
  await checkboxes[11].setValue(true)
  expect(details.findAll('input:checked').map(input => input.attributes('aria-label'))).toEqual([
    '选择项目1（设备认可图）', '选择项目12（设备认可图）',
  ])
  for (const chart of charts) {
    expect(chart.getComponent(PdmCompletionChart).getComponent(WeldingChart).props('option').xAxis)
      .toMatchObject({ data: ['项目1', '项目12'] })
  }
  expect(pies[1].props('label')).toContain('75.00%')
  expect(pies[1].props('option').series).toMatchObject([{ data: [
    { name: '项目1', value: 1 }, { name: '项目12', value: 2 },
  ] }])
  expect(pies[3].props('label')).toContain('50.00%')
  expect(pies[3].props('option').series).toMatchObject([{ data: [
    { name: '项目1', value: 1 }, { name: '项目12', value: 1 },
  ] }])
  await charts[1].getComponent(PdmCompletionChart).trigger('click')
  const nextDialog = wrapper.get('[aria-label="所有项目－分项目 · 设备工作资料 · 完整明细"]')
  const checked = nextDialog.findAll('input:checked')
  expect(checked.map(input => input.attributes('aria-label'))).toEqual(['选择项目1（设备工作资料）', '选择项目12（设备工作资料）'])
  await checked[0].setValue(false)
  expect(bar.getComponent(WeldingChart).props('option').xAxis).toMatchObject({ data: ['项目12'] })
  expect(pies[1].props('label')).toContain('100.00%')
  await checked[1].setValue(false)
  expect(bar.getComponent(WeldingChart).props('option').xAxis).toMatchObject({ data: ['项目1', '项目2', '项目3', '项目4', '项目5'] })

  expect(pies[1].props('label')).toContain('70.00%')
  await bar.trigger('click')
  for (const checkbox of wrapper.get('[aria-label="所有项目－分项目 · 设备认可图 · 完整明细"]').findAll('input[type="checkbox"]').slice(0, 6)) await checkbox.setValue(true)
  expect(wrapper.text()).toContain('已选 6 个项目')
  expect(pies[1].props('option').series).toMatchObject([{ data: Array.from({ length: 6 }, (_, index) => ({ name: `项目${index + 1}`, value: index % 2 + 1 })) }])
  expect(pies[1].props('label')).toContain('75.00%')

  await wrapper.setProps({ panel: { table: { ...table, key: 'equipment:profession:船体' }, filters: createPdmFilters() } })
  expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(0)
  const regrouped = wrapper.get('section[aria-label="设备认可图图表"]').getComponent(PdmCompletionChart)
  expect(regrouped.getComponent(WeldingChart).props('option').xAxis).toMatchObject({
    data: Array.from({ length: 5 }, (_, index) => `项目${index + 1}`),
  })
})

test('equipment and drawing summaries both omit pies', async () => {
  const totals = { total: 10, completed: 6, on_time: 4, total_rate: 60, on_time_rate: 40 }
  const table: PdmSummaryTable = {
    key: 'equipment:summary', kind: 'equipment', title: '设备资料计划完成汇总表', scope_label: '所有项目', group_label: null,
    rows: [{ category: '设备认可图', subtotal: false, ...totals }], totals,
  }
  const wrapper = mount(PdmChartTable, {
    props: { panel: { table, filters: createPdmFilters() }, loading: false },
    global: { plugins: [createPinia()], stubs: { WeldingChart: true } },
  })
  expect(wrapper.findAllComponents(WeldingChart)).toHaveLength(1)
  expect(wrapper.find('.pdm-completion-pies').exists()).toBe(false)
  await wrapper.setProps({ panel: { table: { ...table, key: 'drawing:summary', kind: 'drawing' }, filters: createPdmFilters() } })
  expect(wrapper.findAllComponents(WeldingChart)).toHaveLength(1)
  expect(wrapper.find('.pdm-completion-pies').exists()).toBe(false)
})


test('drawing summary bar opens all category rows and their totals', async () => {
  const totals = { total: 14, completed: 11, on_time: 5, total_rate: 78.57, on_time_rate: 35.71 }
  const table: PdmSummaryTable = {
    key: 'drawing:summary', kind: 'drawing', title: '详设图纸计划完成汇总表', scope_label: '所有项目',
    group_label: null, totals,
    rows: [
      { category: '预审图', subtotal: false, total: 10, completed: 8, on_time: 3, total_rate: 80, on_time_rate: 30 },
      { category: '送审图', subtotal: false, total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null },
      { category: '完工图', subtotal: false, total: 4, completed: 3, on_time: 2, total_rate: 75, on_time_rate: 50 },
    ],
  }
  const wrapper = mount(PdmChartTable, {
    props: { panel: { table, filters: createPdmFilters() }, loading: false },
    attachTo: document.body,
    global: { plugins: [createPinia()], stubs: { teleport: true, WeldingChart: true } },
  })
  expect(wrapper.find('table').exists()).toBe(false)
  await wrapper.getComponent(PdmCompletionChart).trigger('keydown', { key: 'Enter' })
  const details = wrapper.get('[aria-label="所有项目 · 全部明细"] table')
  expect(details.findAll('tbody th[scope="rowgroup"]').map(cell => cell.text())).toEqual(['预审图', '送审图', '完工图'])
  expect(details.get('tbody').text()).toContain('—')
  expect(details.get('tfoot').text()).toContain('78.57%')
})
