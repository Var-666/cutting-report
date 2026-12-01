// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NInput } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import { analyzeWelding, downloadWelding, getLatestWeldingAnalysis, getWeldingReport } from '../src/api/welding'
import AppDatePicker from '../src/components/AppDatePicker.vue'
import AppSelect from '../src/components/AppSelect.vue'
import ReportExportMenu from '../src/components/ReportExportMenu.vue'
import ReportPeriodPicker from '../src/components/ReportPeriodPicker.vue'
import WeldingChart from '../src/components/WeldingChart.vue'
import { useAppStore } from '../src/state/app'
import { weldingRoutes } from '../src/router/weldingRoutes'
import { stubTableLayout } from './table-layout-fixture.mjs'

vi.mock('../src/api/welding', async importOriginal => ({
  ...await importOriginal(), getWeldingReport: vi.fn(), downloadWelding: vi.fn(),
  analyzeWelding: vi.fn(), getLatestWeldingAnalysis: vi.fn(),
}))
vi.mock('../src/api/reportDates', async importOriginal => ({
  ...await importOriginal(), reportToday: () => '2026-10-26',
}))

const dates = { start: '2026-09-01', end: '2026-09-02' }
const line = (id, enabled = true) => ({ id, type: 'welding', name: id, enabled })
const job = (query, label = '当前明细', changes = {}) => ({
  id: 1, start_time: `${query.start} 08:18:00`, end_time: `${query.start} 08:30:00`, serial_number: 'SERIAL-1',
  project_no: 'P01', project_name: label, project_status: 'linked', device_no: 0, robot_no: 2, weld_type_label: '立焊',
  weld_length_m: 18, working_hours: 0.2, state_label: '待确认（1）', quality_reasons: [], ...changes,
})
const data = (query, label = '当前明细', options = {}) => ({
  query, data_version: label, summary: { job_count: 3, involved_part_count: 2 }, total: 25, items: [job(query, label)],
  daily: [], device_distribution: [],
  meta: { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2] }, ...options,
})
const pendingData = (query, label) => data(query, label, {
  meta: { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2], report_data: { refreshing: true, stale: true, data_as_of: '2026-09-02' } },
})

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  getWeldingReport.mockImplementation(async (_kind, query) => data(query))
  downloadWelding.mockResolvedValue(undefined)
  getLatestWeldingAnalysis.mockResolvedValue(null)
})
afterEach(() => {
  vi.useRealTimers()
  resetDeviceContext()
})

async function open(query = dates, enabled = true) {
  stubTableLayout()
  setDeviceCatalog({ default_device_id: 'weld-a', items: [line('weld-a', enabled), line('weld-b')] })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin', children: [weldingRoutes] },
    { path: '/admin/settings/database', component: { render: () => h('h1', '数据库设置') } },
  ] })
  await router.push({ name: 'welding-report', query })
  const pinia = createPinia()
  useAppStore(pinia).reducedMotion = true
  const wrapper = mount(RouterView, { attachTo: document.body,
    global: { plugins: [router, pinia], components: { AppDatePicker, AppSelect, NButton, NInput },
      stubs: { teleport: true, WeldingChart: true } },
  })
  await flushPromises()
  const button = label => wrapper.findAll('button').find(element => element.text() === label)
  const click = async label => { await button(label).trigger('click'); await flushPromises() }
  return {
    wrapper, router, button, click,
    async submit() {
      await wrapper.get('form[aria-label="焊接报表查询"]').trigger('submit')
      await flushPromises()
    },
    async select(label, value) {
      const control = wrapper.findAllComponents(AppSelect).find(component => component.find(`[aria-label="${label}"]`).exists())
      control.vm.$emit('update:modelValue', value)
      await flushPromises()
    },
    async export(format) {
      wrapper.getComponent(ReportExportMenu).vm.$emit('select', format)
      await flushPromises()
    },
  }
}

test('the production page directly displays jobs from the same day and project', async () => {
  getWeldingReport.mockImplementationOnce(async (_kind, query) => data(query, '当前明细', {
    total: 2, summary: { job_count: 2, involved_part_count: 1 },
    items: [
      job(query, '当前明细', { stations: [{ device_no: 0, robot_no: 2 }, { device_no: 1, robot_no: 3 }] }),
      job(query, '当前明细', { id: 2, end_time: `${query.start} 08:20:00`, weld_length_m: 4.5 }),
    ],
  }))
  const { wrapper, router } = await open({ ...dates, device_no: '0' })
  const table = wrapper.get('table')
  expect(wrapper.findAll('table')).toHaveLength(1)
  expect(table.findAll('thead th').map(cell => cell.text())).toEqual([
    '结束时间', '项目号', '项目名称', '工件流水号', '焊接长度(m)', '焊接时间(h)', '等待时长(h)',
    '设备', '机器人', '焊接类型',
  ])
  const rows = table.findAll('tbody tr')
  expect(rows).toHaveLength(2)
  expect(rows[0].findAll('td').map(cell => cell.text())).toEqual([
    '2026年09月01日 08:30:00', 'P01', '当前明细', 'SERIAL-1', '18.000', '0.200', '待核实',
    '0、1', '2、3', '立焊',
  ])
  expect(rows[0].get('[title="作业记录未提供等待事件或等待时长"]').text()).toBe('待核实')
  expect(rows[1].text()).toContain('08:20:00')
  expect(rows[1].text()).toContain('4.500')
  expect(wrapper.text()).toContain('2 条作业 · 焊接件数 1 件')
  expect(getWeldingReport.mock.lastCall[0]).toBe('jobs')
  await router.push('/admin/welding/reports/parts?start=2026-09-03&end=2026-09-04&project_no=P2&page=3')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/admin/welding/reports')
  expect(getWeldingReport.mock.lastCall[1]).toMatchObject({ project_no: 'P2', page: 1 })
})

test('the three production charts use interval statistics and stay tied to applied filters', async () => {
  const devices = [12, 2, 3, 4, 5, 6, 7, 8, 1].map((length, number) => ({ device_no: number, weld_length_m: length }))
  getWeldingReport.mockImplementation(async (_kind, query) => data(query, '当前明细', query.project_no === 'P02' ? {
    daily: [], items: [], total: 0, summary: { involved_part_count: 0 }, device_distribution: [],
  } : {
    daily: [
      { production_date: dates.start, weld_length_m: 18, involved_part_count: 2, job_count: 7 },
      { production_date: dates.end, weld_length_m: 30, involved_part_count: 0, job_count: 3 },
    ],
    device_distribution: devices,
    summary: { involved_part_count: 2, weld_length_m: 48, flat_length_m: 20, vertical_length_m: 24, unknown_length_m: 4 },
  }))
  const page = await open()
  expect(page.button('查看趋势图')).toBeUndefined()
  expect(page.button('收起趋势图')).toBeUndefined()
  const [trend, process] = page.wrapper.findAllComponents(WeldingChart)
  expect(page.wrapper.findAll('h2').map(title => title.text())).toEqual([
    '每日焊接趋势', '设备焊接长度排行（前 8 台）', '焊接工艺长度占比', '焊接作业明细', '智能分析',
  ])
  expect(trend.props('option').series.map(series => [series.name, series.data])).toEqual([
    ['焊接长度', [18, 30]],
  ])
  expect(trend.props('option').xAxis.data).toEqual([dates.start, dates.end])
  expect(trend.props('option').yAxis.name).toBe('m')
  const choices = page.wrapper.get('[aria-label="每日趋势指标"]').findAll('input[type="radio"]')
  await choices[1].setValue(true)
  expect(trend.props('option').yAxis.name).toBe('件')
  expect(trend.props('option').series.map(series => [series.type, series.name, series.data])).toEqual([['bar', '焊接件数', [2, 0]]])
  expect(trend.props('option').tooltip.formatter([{ dataIndex: 0 }])).toContain('焊接长度  18 m\n焊接件数  2 件')
  const deviceRows = () => page.wrapper.findAll('.device-bars li').map(row => [row.get('span').text(), row.get('strong').text()])
  expect(deviceRows()).toEqual([[0, 12], [7, 8], [6, 7], [5, 6], [4, 5], [3, 4], [2, 3], [1, 2]]
    .map(([number, length]) => [`设备 ${number}`, `${length} m`]))
  expect(process.props('option').series[0].data).toEqual([
    { name: '平焊', value: 20 }, { name: '立焊', value: 24 }, { name: '未知工艺', value: 4 },
  ])
  expect(new Set(process.props('option').color).size).toBe(3)
  const processTotal = page.wrapper.get('.process-total strong')
  expect(processTotal.text()).toBe('48')
  expect(processTotal.attributes('title')).toBe('48 m')
  expect(page.wrapper.findAll('.process-list li').map(row => row.findAll('span').at(-1).text())).toEqual(['41.7%', '50%', '8.3%'])
  expect(getWeldingReport).toHaveBeenCalledOnce()
  const plotted = () => page.wrapper.findAllComponents(WeldingChart).map(chart => chart.props('option').series.map(series => series.data))
  const plottedBeforePaging = plotted()
  const devicesBeforePaging = deviceRows()
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingReport.mock.lastCall[1].page).toBe(2)
  expect(plotted()).toEqual(plottedBeforePaging)
  expect(deviceRows()).toEqual(devicesBeforePaging)
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  expect(trend.props('option').series[0].data).toEqual([2, 0])
  await page.submit()
  expect(page.wrapper.text()).toContain('当前条件下暂无焊接作业')
  expect(page.wrapper.findComponent(WeldingChart).exists()).toBe(false)
  expect(page.wrapper.get('.welding-results table').element.closest('[aria-hidden="true"]')).not.toBeNull()
})

test('valid piece counts remain visible when no length distributions can be plotted', async () => {
  getWeldingReport.mockImplementationOnce(async (_kind, query) => data(query, '当前明细', {
    daily: [{ production_date: dates.start, weld_length_m: 0, involved_part_count: 1 }],
    device_distribution: [{ device_no: 0, weld_length_m: 0 }],
    summary: { involved_part_count: 1, weld_length_m: 0 },
  }))
  const page = await open()
  expect(page.wrapper.findAllComponents(WeldingChart)).toHaveLength(1)
  await page.wrapper.get('[aria-label="每日趋势指标"]').findAll('input[type="radio"]')[1].setValue(true)
  expect(page.wrapper.getComponent(WeldingChart).props('option').series[0].data).toEqual([1])
  expect(page.wrapper.text()).toContain('暂无有效设备焊接长度')
  expect(page.wrapper.text()).toContain('暂无有效工艺焊接长度')
})

test('monthly totals below the details omit the date range and stay intact when details are paged', async () => {
  const monthly = [
    { production_month: '2026-10', period_start: '2026-10-01', period_end: '2026-10-02',
      weld_length_m: 15, involved_part_count: 3, working_hours: 1.5, job_count: 10, welding_time: 1.5, waiting_time: null },
    { production_month: '2026-09', period_start: '2026-09-30', period_end: '2026-09-30',
      weld_length_m: 5, involved_part_count: 1, working_hours: 0.5, job_count: 2, welding_time: 0.5, waiting_time: null },
  ]
  getWeldingReport.mockImplementation(async (_kind, query) => data(query, `作业第 ${query.page} 页`, { monthly }))
  const page = await open({ start: '2026-09-30', end: '2026-10-02' })
  const panel = page.wrapper.findAll('section').find(section => section.find('h2').exists() && section.get('h2').text() === '月度焊接汇总')
  expect(page.wrapper.findAll('h2').map(title => title.text()).slice(-3)).toEqual(['焊接作业明细', '月度焊接汇总', '智能分析'])
  expect(panel.findAll('thead th').map(cell => cell.text())).not.toContain('统计区间')
  const monthlyRows = () => panel.findAll('tbody tr').map(row => row.findAll('td').map(cell => cell.text()))
  expect(monthlyRows()).toEqual([
    ['2026年10月', '15.000', '1.500', '3', '待核实', '10'],
    ['2026年09月', '5.000', '0.500', '1', '待核实', '2'],
  ])
  const applied = monthlyRows()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingReport.mock.lastCall[1]).toMatchObject({ project_no: '', page: 2 })
  expect(monthlyRows()).toEqual(applied)
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 2 页')
})

const weldingAnalysis = overview => ({
  overview, status: 'success', mode: 'model', data_version: '当前明细', generated_at: '2026-09-02T10:00:00+08:00',
  features: '长度分布', risks: '核查等待时长', suggestions: '补录来源数据', facts: [],
})

test('welding analysis restores its saved result and uses applied filters and version on generation and retry', async () => {
  getLatestWeldingAnalysis.mockResolvedValueOnce(weldingAnalysis('先前焊接分析'))
  const page = await open({ ...dates, project_no: 'P01', device_no: '0' })
  const panel = page.wrapper.get('.analysis-panel')
  expect(panel.text()).toContain('先前焊接分析')
  expect(getLatestWeldingAnalysis).toHaveBeenCalledWith('jobs', expect.objectContaining({ project_no: 'P01', device_no: 0 }), '当前明细', expect.any(AbortSignal), 'weld-a')
  expect(analyzeWelding).not.toHaveBeenCalled()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getLatestWeldingAnalysis).toHaveBeenCalledOnce()
  analyzeWelding.mockRejectedValueOnce(new Error('智能分析模型尚未启用'))
  await page.click('重新分析')
  expect(analyzeWelding).toHaveBeenCalledWith('jobs', expect.objectContaining({ ...dates, project_no: 'P01', device_no: 0, page: 2 }), '当前明细', expect.any(AbortSignal), 'weld-a')
  expect(panel.get('[role="alert"]').text()).toContain('智能分析模型尚未启用')
  expect(panel.text()).toContain('先前焊接分析')
  analyzeWelding.mockResolvedValueOnce(weldingAnalysis('已更新焊接分析'))
  await page.click('重试')
  expect(panel.text()).toContain('已更新焊接分析')
  expect(analyzeWelding).toHaveBeenCalledTimes(2)
})

test('switching applied project cancels an earlier welding analysis and excludes its result', async () => {
  let complete
  analyzeWelding.mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
  const page = await open({ ...dates, project_no: 'P01' })
  await page.click('生成分析')
  const signal = analyzeWelding.mock.lastCall[3]
  expect(signal.aborted).toBe(false)
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.submit()
  expect(signal.aborted).toBe(true)
  expect(getLatestWeldingAnalysis.mock.lastCall[1].project_no).toBe('P02')
  complete(weldingAnalysis('错误范围的旧分析'))
  await flushPromises()
  expect(page.wrapper.get('.analysis-panel').text()).not.toContain('错误范围的旧分析')
  expect(page.button('生成分析').element.disabled).toBe(false)
})

test('opens a single job from the table without another data request', async () => {
  const page = await open({ ...dates, device_no: '0', project_no: 'P01' })
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('未提交的项目')
  await page.wrapper.get('button[aria-label="查看作业详情：2026年09月01日 08:30:00"]').trigger('click')
  await flushPromises()
  const drawer = page.wrapper.get('[aria-label="焊接作业详情"]')
  expect(drawer.text()).toContain('工艺与作业产出')
  expect(drawer.text()).toContain('08:18')
  expect(drawer.text()).toContain('P01')
  expect(getWeldingReport).toHaveBeenCalledOnce()
})

test('a disabled line stays navigable without issuing a report and links to database setup', async () => {
  const page = await open(dates, false)
  expect(getWeldingReport).not.toHaveBeenCalled()
  expect(page.wrapper.text()).toContain('焊接数据库尚未启用')
  expect(page.button('配置数据库')).toBeDefined()
  expect(page.wrapper.find('form[aria-label="焊接报表查询"]').exists()).toBe(false)
  await page.click('配置数据库')
  expect(page.router.currentRoute.value.path).toBe('/admin/settings/database')
})

test('replaces a retained snapshot in a background read without submitting filter drafts', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  getWeldingReport.mockImplementationOnce(async (_kind, query) => pendingData(query, '当前快照'))
    .mockImplementationOnce(async (_kind, query) => data(query, '后台完成', { total: 36 }))
  const page = await open({ ...dates, device_no: '1' })
  expect(page.wrapper.text()).toContain('设备 1')
  expect(page.wrapper.get('.welding-results').text()).toContain('正在更新')
  expect(page.wrapper.get('.welding-results .app-report-table').attributes('aria-busy')).toBe('false')
  await page.select('设备', 2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingReport.mock.lastCall).toEqual(['jobs', expect.objectContaining({ device_no: 1 }), expect.any(AbortSignal), false, expect.objectContaining({ lineId: 'weld-a', mode: 'poll' })])
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  expect(page.wrapper.text()).toContain('36 条作业')
  const control = page.wrapper.findAllComponents(AppSelect).find(component => component.find('[aria-label="设备"]').exists())
  expect(control.props('modelValue')).toBe(2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingReport).toHaveBeenCalledTimes(2)
})

test('a new filter cancels the old snapshot poll, and the report stops checking at its cap', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  let snapshot
  let finishOld
  getWeldingReport.mockImplementationOnce(async (_kind, query) => pendingData(query, '旧快照'))
    .mockImplementationOnce((_kind, query) => new Promise(resolve => { finishOld = () => resolve(data(query, '迟到的快照')) }))
    .mockImplementation(async (_kind, query) => snapshot ??= pendingData(query, '新范围快照'))
  const page = await open()
  await vi.advanceTimersByTimeAsync(5000)
  const oldSignal = getWeldingReport.mock.lastCall[2]
  await page.select('设备', 0)
  await page.submit()
  expect(oldSignal.aborted).toBe(true)
  finishOld()
  await flushPromises()
  expect(page.wrapper.text()).not.toContain('迟到的快照')
  expect(getWeldingReport.mock.lastCall[1].device_no).toBe(0)
  await vi.advanceTimersByTimeAsync(76 * 5000)
  const polls = getWeldingReport.mock.calls.filter(([, query, , , options]) => query.device_no === 0 && options.mode === 'poll')
  expect(polls).toHaveLength(75)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingReport).toHaveBeenCalledTimes(78)
  expect(page.wrapper.get('.welding-results').text()).not.toContain('正在更新')
})

test('draft filters are visible beside the applied query and failures leave the applied scope for exports', async () => {
  const page = await open({ ...dates, device_no: '1' })
  await page.select('设备', 2)
  expect(page.wrapper.text()).toContain('筛选条件已修改')
  let fail
  getWeldingReport.mockImplementationOnce(() => new Promise((resolve, reject) => { fail = reject }))
  await page.submit()
  expect(page.wrapper.text()).toContain('设备 1')
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  fail(new Error('来源暂不可用'))
  await flushPromises()
  expect(page.wrapper.get('[role="alert"]').text()).toContain('来源暂不可用')
  expect(page.wrapper.text()).toContain('设备 1')
  await page.export('csv')
  expect(new URL(downloadWelding.mock.lastCall[0], 'http://localhost').searchParams.get('device_no')).toBe('1')
  expect(getWeldingReport.mock.lastCall[4]).toMatchObject({ lineId: 'weld-a', mode: 'read' })
  const filters = new URL(downloadWelding.mock.lastCall[0], 'http://localhost').searchParams
  expect(filters.get('report_type')).toBe('production')
})

test('the daily view invalidates impossible date drafts, deduplicates an active submit and still allows explicit refresh', async () => {
  const page = await open()
  const range = page.wrapper.getComponent(ReportPeriodPicker)
  for (const [start, end] of [
    ['', dates.end], [dates.start, ''], ['2026-02-30', dates.end],
    ['2026-10-27', '2026-10-26'], ['2025-01-01', '2026-10-26'],
  ]) {
    range.vm.$emit('update:startDate', start)
    range.vm.$emit('update:endDate', end)
    await page.submit()
    expect(page.wrapper.text()).toContain('请选择有效日期区间')
    expect(getWeldingReport).toHaveBeenCalledOnce()
  }
  range.vm.$emit('update:startDate', dates.start)
  range.vm.$emit('update:endDate', dates.end)
  const pending = []
  getWeldingReport.mockImplementationOnce((_kind, query, signal) => new Promise(resolve => pending.push({ query, signal, resolve })))
  await page.submit()
  await page.submit()
  expect(getWeldingReport).toHaveBeenCalledTimes(2)
  expect(pending[0].signal.aborted).toBe(false)
  expect(page.wrapper.get('.welding-results').text()).toContain('正在更新')
  expect(page.wrapper.get('.welding-results .app-report-table').attributes('aria-busy')).toBe('false')
  expect(page.wrapper.get('button[aria-label="第 2 页"]').attributes('disabled')).toBeUndefined()
  pending[0].resolve(data(pending[0].query, '第一次刷新'))
  await flushPromises()
  await page.submit()
  expect(getWeldingReport).toHaveBeenCalledTimes(3)
  expect(getWeldingReport.mock.lastCall[4]).toMatchObject({ lineId: 'weld-a', mode: 'refresh' })
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingReport.mock.lastCall[1].page).toBe(2)
  expect(getWeldingReport.mock.lastCall[4]).toMatchObject({ lineId: 'weld-a', mode: 'read' })
})

test('daily keeps verified rows through failure and distinguishes the next empty result', async () => {
  const page = await open()
  expect(page.wrapper.text()).toContain('25 条作业')
  getWeldingReport.mockRejectedValueOnce(new Error('来源不可用'))
  await page.submit()
  expect(page.wrapper.text()).toContain('来源不可用')
  expect(page.wrapper.text()).toContain('25 条作业')
  getWeldingReport.mockImplementationOnce(async (_kind, query) =>
    data(query, '空区间', { items: [], total: 0, summary: { job_count: 0, involved_part_count: 0 } }))
  await page.click('重试')
  expect(page.wrapper.text()).not.toContain('来源不可用')
  expect(page.wrapper.text()).toContain('当前条件下暂无焊接作业')
})
