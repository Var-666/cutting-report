// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NInput } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { createReport, waitForReport, downloadReportPdf } from '../src/api/reportExport'
import { getReportStatus, listReports } from '../src/api/cutting'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import { analyzeWelding, downloadWelding, getLatestWeldingAnalysis, getWeldingDailyWait, getWeldingMonths, getWeldingWorkpieceJobs } from '../src/api/welding'
import AppDatePicker from '../src/components/AppDatePicker.vue'
import AppSelect from '../src/components/AppSelect.vue'
import ReportExportMenu from '../src/components/ReportExportMenu.vue'
import ReportPeriodPicker from '../src/components/ReportPeriodPicker.vue'
import WeldingChart from '../src/components/WeldingChart.vue'
import { useAppStore } from '../src/state/app'
import { weldingRoutes } from '../src/router/weldingRoutes'
import { stubTableLayout } from './table-layout-fixture.mjs'

const { getWeldingWorkpieces, getWeeklyReport } = vi.hoisted(() => ({ getWeldingWorkpieces: vi.fn(), getWeeklyReport: vi.fn() }))

vi.mock('../src/api/welding', async importOriginal => ({
  ...await importOriginal(), downloadWelding: vi.fn(),
  getWeldingReport: (kind, ...args) => (kind === 'dashboard' ? getWeeklyReport : getWeldingWorkpieces)(kind, ...args),
  analyzeWelding: vi.fn(), getLatestWeldingAnalysis: vi.fn(), getWeldingDailyWait: vi.fn(), getWeldingMonths: vi.fn(), getWeldingWorkpieceJobs: vi.fn(),
}))
vi.mock('../src/api/reportExport', async importOriginal => ({
  ...await importOriginal(), createReport: vi.fn(), waitForReport: vi.fn(), downloadReportPdf: vi.fn(),
}))
vi.mock('../src/api/cutting', async importOriginal => ({
  ...await importOriginal(), getReportStatus: vi.fn(), listReports: vi.fn(),
}))
vi.mock('../src/api/reportDates', async importOriginal => ({
  ...await importOriginal(), reportToday: () => '2026-10-26',
}))

const dates = { start: '2026-09-01', end: '2026-09-02' }
const line = (id, enabled = true) => ({ id, type: 'welding', name: id, enabled })
const job = (query, label = '当前明细', changes = {}) => ({
  id: 1, start_time: `${query.start} 08:18:00`, end_time: `${query.start} 08:30:00`, serial_number: 'SERIAL-1',
  project_no: 'P01', project_name: label, project_status: 'linked', device_no: 0, robot_no: 2, weld_type_label: '立焊',
  weld_length_m: 18, working_hours: 0.2, job_count: 1, state_label: '待确认（1）', quality_reasons: [], ...changes,
})
const data = (query, label = '当前明细', options = {}) => ({
  query, data_version: label, summary: { job_count: 3, involved_part_count: 2 }, total: 25, items: [job(query, label)],
  daily: [], device_distribution: [], speed_distribution: [],
  meta: { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2] }, ...options,
})
const pendingData = (query, label) => data(query, label, {
  meta: { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2], report_data: { refreshing: true, stale: true, data_as_of: '2026-09-02' } },
})

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query))
  getWeeklyReport.mockImplementation(async (_kind, query) => data(query, '近一周', {
    summary: { weld_length_m: 0, involved_part_count: 0 },
  }))
  downloadWelding.mockResolvedValue(undefined)
  getLatestWeldingAnalysis.mockResolvedValue(null)
  getWeldingDailyWait.mockResolvedValue({ rows: [] })
  getWeldingMonths.mockResolvedValue({ rows: [] })
  getWeldingWorkpieceJobs.mockImplementation(async (_line, query) => ({ items: [job(query)], total: 1 }))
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

test('daily waiting KPI sums both devices regardless of report filters and hides incomplete totals', async () => {
  const rows = [
    { device_no: 0, data_as_of: '2026-09-02T17:00:00+08:00', power_on_hours: 9, welding_hours: 2.5, waiting_hours: 6.5 },
    { device_no: 1, data_as_of: '2026-09-02T16:59:00+08:00', power_on_hours: 8, welding_hours: 5, waiting_hours: 3 },
  ]
  getWeldingDailyWait.mockResolvedValueOnce({ rows })
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => {
    const payload = data(query)
    payload.meta.devices = [0, 1]
    return payload
  })
  const page = await open({ ...dates, project_no: 'P01' })
  const card = page.wrapper.get('.welding-report-kpis article[aria-label="每日等待时长"]')
  expect(getWeldingDailyWait).toHaveBeenCalledWith('weld-a', dates.end, expect.any(AbortSignal))
  expect(card.text()).toContain('9.50')
  expect(card.text()).toContain('2026年09月02日 · 2 台合计')
  expect(card.text()).toContain('累计截至 16:59:00–17:00:00')

  await page.select('设备', 0)
  await page.submit()
  expect(card.text()).toContain('9.50')
  expect(getWeldingDailyWait).toHaveBeenCalledOnce()

  let resolveRead
  getWeldingDailyWait.mockImplementationOnce(() => new Promise(resolve => { resolveRead = resolve }))
  await page.submit()
  expect(card.attributes('aria-busy')).toBe('true')
  resolveRead({ rows: [rows[0]] })
  await flushPromises()
  expect(card.text()).toContain('待核实')
  expect(card.text()).not.toContain('6.50')

  getWeldingDailyWait.mockRejectedValueOnce(new Error('只读权限不足'))
  await page.submit()
  expect(card.text()).toContain('读取失败')
  expect(page.wrapper.text()).toContain('当前明细')
})

test('the production page displays all aggregate rows when some workpiece details exceed the snapshot budget', async () => {
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => data(query, '当前明细', {
    total: 2, summary: { job_count: 3, involved_part_count: 2 },
    workpiece_jobs_limited: true,
    items: [
      job(query, '当前明细', { job_count: 2 }),
      job(query, '当前明细', { id: 2, serial_number: 'SERIAL-2', end_time: `${query.start} 08:20:00`, weld_length_m: 4.567, working_hours: 0.067 }),
    ],
  }))
  const { wrapper, router } = await open({ ...dates, device_no: '0' })
  const table = wrapper.get('table')
  expect(table.findAll('thead th').map(cell => cell.text())).toEqual([
    '项目号', '项目名称', '工件流水号', '最后作业结束时间', '焊接长度(m)', '焊接时间(h)', '作业数',
  ])
  const rows = table.findAll('tbody tr')
  expect(rows).toHaveLength(2)
  expect(rows[0].findAll('td').map(cell => cell.text())).toEqual([
    'P01', '当前明细', 'SERIAL-1', '2026年09月01日 08:30:00', '18.00', '0.20', '2',
  ])
  expect(rows[1].findAll('td').slice(4).map(cell => cell.text())).toEqual(['4.57', '0.07', '1'])
  expect(wrapper.text()).toContain('2 件工件 · 3 条作业')
  expect(wrapper.text()).toContain('部分工件的作业未纳入明细快照')
  expect(getWeldingWorkpieces.mock.lastCall[0]).toBe('workpieces')
  await router.push('/admin/welding/reports/parts?start=2026-09-03&end=2026-09-04&project_no=P2&page=3')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/admin/welding/reports')
  expect(getWeldingWorkpieces.mock.lastCall[1]).toMatchObject({ project_no: 'P2', page: 1 })
})

test('production cards and charts use interval statistics and stay tied to applied filters', async () => {
  const projectOutput = [
    { project_no: 'P01', project_name: '江屿号', project_status: 'linked', weld_length_m: 40, welding_time: 1, involved_part_count: 2 },
    { project_no: null, project_name: null, project_status: 'unassigned', weld_length_m: 8, welding_time: 0.25, involved_part_count: 0 },
  ]
  getWeeklyReport.mockImplementationOnce(async (_kind, query) => data(query, '近一周', {
    daily: [{ production_date: '2026-10-26', weld_length_m: 18, involved_part_count: 2 }],
    summary: { weld_length_m: 18, involved_part_count: 2 },
  }))
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, '当前明细', query.project_no === 'P02' ? {
    daily: [], items: [], total: 0, summary: { involved_part_count: 0, weld_length_m: 0, working_hours: 0 }, device_distribution: [],
  } : {
    daily: [
      { production_date: dates.start, weld_length_m: 18, involved_part_count: 2, job_count: 7 },
      { production_date: dates.end, weld_length_m: 30, involved_part_count: 0, job_count: 3 },
    ],
    project_output: projectOutput,
    summary: { involved_part_count: 2, weld_length_m: 48, working_hours: 1.25, flat_length_m: 20, vertical_length_m: 24, unknown_length_m: 4 },
  }))
  const page = await open()
  const cards = () => page.wrapper.findAll('.welding-report-kpis article').map(card => [
    card.get('.welding-kpi-title').text(), card.get('strong').text(), card.find('.welding-kpi-value small').exists() ? card.get('.welding-kpi-value small').text() : '',
  ])
  const appliedCards = [['焊接长度', '48.0', 'm'], ['焊接时间', '1.3', 'h'], ['焊接件数', '2.0', '件'], ['每日等待时长', '待核实', '']]
  expect(cards()).toEqual(appliedCards)
  expect(page.button('查看趋势图')).toBeUndefined()
  expect(page.button('收起趋势图')).toBeUndefined()
  const [trend, process] = page.wrapper.findAllComponents(WeldingChart)
  expect(page.wrapper.findAll('h2').map(title => title.text())).toEqual([
    '每日焊接趋势', '项目焊接产出', '焊接工艺长度占比', '焊接工件明细', '月度焊接汇总', '智能分析',
  ])
  expect(trend.props('option').series.map(series => [series.name, series.data])).toEqual([
    ['焊接长度', [0, 0, 0, 0, 0, 0, 18]],
  ])
  expect(trend.props('option').xAxis.data.at(-1)).toBe('2026-10-26')
  expect(trend.props('option').yAxis.name).toBe('m')
  const choices = page.wrapper.get('[aria-label="每日趋势指标"]').findAll('input[type="radio"]')
  await choices[1].setValue(true)
  expect(trend.props('option').yAxis.name).toBe('件')
  expect(trend.props('option').series.map(series => [series.type, series.name, series.data])).toEqual([['bar', '焊接件数', [0, 0, 0, 0, 0, 0, 2]]])
  expect(trend.props('option').tooltip.formatter([{ dataIndex: 6 }])).toContain('焊接长度  18 m\n焊接件数  2 件')
  const projectRows = () => page.wrapper.findAll('.project-bars li').map(row => [
    row.get('.project-label').text(), row.get('strong').text(), row.get('.project-values > small').text(),
  ])
  expect(projectRows()).toEqual([['江屿号 · P01', '40.000 m', '1.000 h · 2 件'], ['未归属项目', '8.000 m', '0.250 h · 0 件']])
  expect(process.props('option').series[0].data).toEqual([
    { name: '平焊', value: 20 }, { name: '立焊', value: 24 }, { name: '未知工艺', value: 4 },
  ])
  expect(new Set(process.props('option').color).size).toBe(3)
  const processTotal = page.wrapper.get('.process-total strong')
  expect(processTotal.text()).toBe('48')
  expect(processTotal.attributes('title')).toBe('48 m')
  expect(page.wrapper.findAll('.process-list li').map(row => row.findAll('span').at(-1).text())).toEqual(['41.7%', '50%', '8.3%'])
  expect(getWeldingWorkpieces).toHaveBeenCalledOnce()
  const plotted = () => page.wrapper.findAllComponents(WeldingChart).map(chart => chart.props('option').series.map(series => series.data))
  const plottedBeforePaging = plotted()
  const projectsBeforePaging = projectRows()
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingWorkpieces.mock.lastCall[1].page).toBe(2)
  expect(plotted()).toEqual(plottedBeforePaging)
  expect(projectRows()).toEqual(projectsBeforePaging)
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  expect(trend.props('option').series[0].data.at(-1)).toBe(2)
  expect(cards()).toEqual(appliedCards)
  await page.submit()
  expect(cards().map(([, value]) => value)).toEqual(['0.0', '0.0', '0.0', '待核实'])
  expect(page.wrapper.text()).toContain('当前条件下暂无焊接工件')
  expect(page.wrapper.findAllComponents(WeldingChart)).toHaveLength(1)
  expect(page.wrapper.getComponent(WeldingChart).props('option').series[0].data).toEqual(Array(7).fill(0))
  expect(page.wrapper.get('.welding-results table').element.closest('[aria-hidden="true"]')).not.toBeNull()
})

test('valid piece counts remain visible when no length distributions can be plotted', async () => {
  getWeeklyReport.mockImplementationOnce(async (_kind, query) => data(query, '近一周', {
    daily: [{ production_date: '2026-10-26', weld_length_m: 0, involved_part_count: 1 }],
    summary: { involved_part_count: 1, weld_length_m: 0 },
  }))
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => data(query, '当前明细', {
    daily: [{ production_date: dates.start, weld_length_m: 0, involved_part_count: 1 }],
    device_distribution: [{ device_no: 0, weld_length_m: 0 }],
    summary: { involved_part_count: 1, weld_length_m: 0 },
  }))
  const page = await open()
  expect(page.wrapper.findAllComponents(WeldingChart)).toHaveLength(1)
  await page.wrapper.get('[aria-label="每日趋势指标"]').findAll('input[type="radio"]')[1].setValue(true)
  expect(page.wrapper.getComponent(WeldingChart).props('option').series[0].data).toEqual([0, 0, 0, 0, 0, 0, 1])
  expect(page.wrapper.text()).toContain('暂无项目产出数据')
  expect(page.wrapper.text()).toContain('暂无有效工艺焊接长度')
})

test('the daily chart stays on the latest seven days with yesterday restored in the report', async () => {
  getWeeklyReport.mockImplementation(async (_kind, query) => data(query, '近一周', {
        daily: [
          { production_date: '2026-10-21', weld_length_m: 14, involved_part_count: 2 },
          { production_date: '2026-10-26', weld_length_m: 4, involved_part_count: 1 },
        ],
        summary: { weld_length_m: 18, involved_part_count: 2 },
      }))
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, '指定日期明细', {
        daily: [{ production_date: query.start, weld_length_m: 4, involved_part_count: 1 }],
        summary: { job_count: 1, weld_length_m: 4, working_hours: 0.25, involved_part_count: 1 },
      }))
  const yesterday = '2026-10-25'
  const page = await open({ start: yesterday, end: yesterday, project_no: 'P01', device_no: '0' })
  expect(getWeldingWorkpieces.mock.calls[0].slice(0, 2)).toEqual([
    'workpieces', expect.objectContaining({ start: yesterday, end: yesterday }),
  ])
  expect(getWeeklyReport.mock.calls[0][1]).toEqual({ start: '2026-10-20', end: '2026-10-26', project_no: 'P01', device_no: '0' })
  const panel = page.wrapper.get('.production-trend')
  expect(panel.text()).toContain('最近 7 天')
  expect(page.wrapper.get('.welding-report-kpis').text()).toContain('4.0')
  const option = panel.getComponent(WeldingChart).props('option')
  expect(option.xAxis.data).toEqual(['2026-10-20', '2026-10-21', '2026-10-22', '2026-10-23', '2026-10-24', '2026-10-25', '2026-10-26'])
  expect(option.xAxis.axisLabel.showMaxLabel).toBe(true)
  expect(option.series[0].data).toEqual([0, 14, 0, 0, 0, 0, 4])
  expect(panel.text()).toContain('区间焊接件数 2')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeeklyReport).toHaveBeenCalledOnce()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.submit()
  expect(getWeeklyReport.mock.lastCall[1].project_no).toBe('P02')
  await page.router.push({ query: { ...dates, project_no: 'P02', device_no: '0' } })
  await flushPromises()
  expect(panel.getComponent(WeldingChart).props('option').xAxis.data).toEqual(option.xAxis.data)
  expect(getWeeklyReport).toHaveBeenCalledTimes(2)
})

test('monthly chart and table share the same totals below the details and stay intact when details are paged', async () => {
  const monthly = [
    { production_month: '2026-10', period_start: '2026-10-01', period_end: '2026-10-02',
      weld_length_m: 15, involved_part_count: 3, working_hours: 1.5, job_count: 10, welding_time: 1.5, waiting_time: null },
    { production_month: '2026-09', period_start: '2026-09-30', period_end: '2026-09-30',
      weld_length_m: 5, involved_part_count: 1, working_hours: 0.5, job_count: 2, welding_time: 0.5, waiting_time: null },
  ]
  getWeldingMonths.mockResolvedValue({ rows: monthly })
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, `作业第 ${query.page} 页`))
  const page = await open({ start: '2026-09-30', end: '2026-10-02' })
  const panel = page.wrapper.findAll('section').find(section => section.find('h2').exists() && section.get('h2').text() === '月度焊接汇总')
  expect(page.wrapper.findAll('h2').map(title => title.text()).slice(-3)).toEqual(['焊接工件明细', '月度焊接汇总', '智能分析'])
  const monthlyTrend = panel.getComponent(WeldingChart)
  const option = monthlyTrend.props('option')
  expect(option.grid).toHaveLength(2)
  expect(option.xAxis.map(axis => axis.data)).toEqual([['2026-09', '2026-10'], ['2026-09', '2026-10']])
  expect(option.series.map(series => [series.name, series.type, series.xAxisIndex, series.yAxisIndex, series.data])).toEqual([
    ['焊接长度', 'line', 0, 0, [5, 15]], ['焊接件数', 'line', 1, 1, [1, 3]],
  ])
  expect(new Set(option.series.map(series => series.lineStyle.color)).size).toBe(2)
  expect(panel.findAll('input[type="radio"]')).toHaveLength(0)
  expect(panel.findAll('thead th').map(cell => cell.text())).toEqual([
    '序号', '生产月份', '焊接长度(m)', '焊接时间(h)', '焊接件数', '作业数',
  ])
  const monthlyRows = () => panel.findAll('tbody tr').filter(row => !row.find('.n-data-table-td--summary').exists())
    .map(row => row.findAll('td').map(cell => cell.text()))
  expect(monthlyRows()).toEqual([
    ['1', '2026年10月', '15.000', '1.500', '3', '10'],
    ['2', '2026年09月', '5.000', '0.500', '1', '2'],
  ])
  expect(panel.findAll('.n-data-table-td--summary').map(cell => cell.text())).toEqual(['汇总', '', '20.000', '2.000', '4', '12'])
  const applied = monthlyRows()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingWorkpieces.mock.lastCall[1]).toMatchObject({ project_no: '', page: 2 })
  expect(getWeldingMonths).toHaveBeenCalledExactlyOnceWith('weld-a', '', '', expect.any(AbortSignal), 'read')
  expect(monthlyRows()).toEqual(applied)
  expect(monthlyTrend.props('option')).toBe(option)
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 2 页')
  await page.submit()
  expect(getWeldingMonths.mock.lastCall.slice(0, 3)).toEqual(['weld-a', 'P02', ''])
})

test('monthly panel preserves independent loading, retry and empty states', async () => {
  let fail
  getWeldingMonths.mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = reject }))
  const page = await open()
  const panel = page.wrapper.findAll('section').find(section => section.find('h2').exists() && section.get('h2').text() === '月度焊接汇总')
  expect(panel.get('[role="status"]').text()).toContain('正在读取月度焊接数据')
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('当前明细')
  fail(new Error('月度数据暂时不可用'))
  await flushPromises()
  expect(panel.get('[role="alert"]').text()).toContain('月度焊接数据读取失败')
  await page.click('重新查询')
  expect(panel.text()).toContain('暂无月度焊接数据')
  expect(panel.find('button').exists()).toBe(false)
  expect(getWeldingMonths.mock.lastCall[4]).toBe('refresh')
})

const weldingAnalysis = overview => ({
  overview, status: 'success', mode: 'model', data_version: '当前明细', generated_at: '2026-09-02T10:00:00+08:00',
  features: '长度分布', risks: '核查等待时长', suggestions: '补录来源数据', facts: [],
})

test('pagination works in both directions while welding analysis is generating', async () => {
  let complete
  analyzeWelding.mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, `作业第 ${query.page} 页`, { data_version: '同一分析范围' }))
  const page = await open()
  await page.click('生成分析')
  const signal = analyzeWelding.mock.lastCall[3]
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 2 页')
  await page.wrapper.get('button[aria-label="上一页"]').trigger('click')
  await flushPromises()
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 1 页')
  expect(signal.aborted).toBe(false)
  complete(weldingAnalysis('翻页后仍显示分析结果'))
  await flushPromises()
  expect(page.wrapper.get('.analysis-panel').text()).toContain('翻页后仍显示分析结果')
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
  expect(analyzeWelding).toHaveBeenCalledWith('jobs', expect.objectContaining({ ...dates, project_no: 'P01', device_no: 0, page: 2 }), '当前明细', expect.any(AbortSignal), 'weld-a', true)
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

test('opening a workpiece loads its jobs under the applied filters and pages inside the drawer', async () => {
  getWeldingWorkpieceJobs.mockImplementation(async (_line, query, _serial, page) => ({
    items: [job(query, `作业第 ${page} 页`, {
      stations: [{ device_no: 0, robot_no: 2 }, { device_no: 1, robot_no: 2 }],
    })],
    total: 12,
  }))
  const page = await open({ ...dates, device_no: '0', project_no: 'P01' })
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('未提交项目')
  await page.wrapper.get('.welding-results tbody tr').trigger('keydown', { key: 'Enter' })
  await flushPromises()
  const drawer = page.wrapper.get('[aria-label="工件焊接作业"]')
  expect(drawer.text()).toContain('SERIAL-1')
  expect(drawer.text()).toContain('0、1')
  expect(getWeldingWorkpieceJobs).toHaveBeenCalledWith('weld-a', expect.objectContaining({
    ...dates, project_no: 'P01', device_no: 0, page: 1,
  }), 'SERIAL-1', 1, 10, expect.any(AbortSignal), undefined)
  await drawer.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(drawer.text()).toContain('作业第 2 页')
  expect(getWeldingWorkpieceJobs.mock.lastCall[1].page).toBe(1)
  expect(getWeldingWorkpieceJobs.mock.lastCall[3]).toBe(2)
  expect(getWeldingWorkpieces).toHaveBeenCalledOnce()
  expect(page.router.currentRoute.value.query.page).toBe('1')
})

test('a workpiece drilldown shows loading, a retryable error, and an empty result', async () => {
  let reject
  getWeldingWorkpieceJobs.mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail }))
    .mockResolvedValueOnce({ items: [], total: 0 })
  const page = await open()
  await page.wrapper.get('.welding-results tbody tr').trigger('click')
  await flushPromises()
  const drawer = page.wrapper.get('[aria-label="工件焊接作业"]')
  expect(drawer.text()).toContain('正在读取焊接作业')
  reject(new Error('来源不可用'))
  await flushPromises()
  expect(drawer.get('[role="alert"]').text()).toContain('来源不可用')
  await drawer.findAll('button').find(button => button.text() === '重试').trigger('click')
  await flushPromises()
  expect(drawer.text()).toContain('当前条件下暂无焊接作业')
})

test('a disabled line stays navigable without issuing a report and links to database setup', async () => {
  const page = await open(dates, false)
  expect(getWeldingWorkpieces).not.toHaveBeenCalled()
  expect(page.wrapper.text()).toContain('焊接数据库尚未启用')
  expect(page.button('配置数据库')).toBeDefined()
  expect(page.wrapper.find('form[aria-label="焊接报表查询"]').exists()).toBe(false)
  await page.click('配置数据库')
  expect(page.router.currentRoute.value.path).toBe('/admin/settings/database')
})

test('replaces a retained snapshot in a background read without submitting filter drafts', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => pendingData(query, '当前快照'))
    .mockImplementationOnce(async (_kind, query) => data(query, '后台完成', { total: 36 }))
  const page = await open({ ...dates, device_no: '1' })
  expect(page.wrapper.text()).toContain('设备 1')
  expect(page.wrapper.get('.welding-results').text()).toContain('正在更新')
  expect(page.wrapper.get('.welding-results .app-report-table').attributes('aria-busy')).toBe('false')
  await page.select('设备', 2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingWorkpieces.mock.lastCall).toEqual(['workpieces', expect.objectContaining({ device_no: 1 }), expect.any(AbortSignal), false, expect.objectContaining({ lineId: 'weld-a', mode: 'poll' })])
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  expect(page.wrapper.text()).toContain('36 件工件')
  const control = page.wrapper.findAllComponents(AppSelect).find(component => component.find('[aria-label="设备"]').exists())
  expect(control.props('modelValue')).toBe(2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(2)
})

test('a new filter cancels the old snapshot poll, and the report stops checking at its cap', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  let snapshot
  let finishOld
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => pendingData(query, '旧快照'))
    .mockImplementationOnce((_kind, query) => new Promise(resolve => { finishOld = () => resolve(data(query, '迟到的快照')) }))
    .mockImplementation(async (_kind, query) => snapshot ??= pendingData(query, '新范围快照'))
  const page = await open()
  await vi.advanceTimersByTimeAsync(5000)
  const oldSignal = getWeldingWorkpieces.mock.lastCall[2]
  await page.select('设备', 0)
  await page.submit()
  expect(oldSignal.aborted).toBe(true)
  finishOld()
  await flushPromises()
  expect(page.wrapper.text()).not.toContain('迟到的快照')
  expect(getWeldingWorkpieces.mock.lastCall[1].device_no).toBe(0)
  await vi.advanceTimersByTimeAsync(76 * 5000)
  const polls = getWeldingWorkpieces.mock.calls.filter(([, query, , , options]) => query.device_no === 0 && options.mode === 'poll')
  expect(polls).toHaveLength(75)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(78)
  expect(page.wrapper.get('.welding-results').text()).not.toContain('正在更新')
})

test('draft filters are visible beside the applied query and failures leave the applied scope for exports', async () => {
  const page = await open({ ...dates, device_no: '1' })
  expect(page.wrapper.get('h1').text()).toBe('焊接生产报表')
  expect(page.button('更新报表')).toBeDefined()
  await page.select('设备', 2)
  expect(page.wrapper.get('.standard-report-query__pending[role="status"]').text()).toBe('筛选条件已修改，仍显示上次结果')
  expect(page.button('应用筛选')).toBeDefined()
  let fail
  getWeldingWorkpieces.mockImplementationOnce(() => new Promise((resolve, reject) => { fail = reject }))
  await page.submit()
  expect(page.wrapper.text()).toContain('设备 1')
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  fail(new Error('来源暂不可用'))
  await flushPromises()
  expect(page.wrapper.get('[role="alert"]').text()).toContain('来源暂不可用')
  expect(page.wrapper.text()).toContain('设备 1')
  await page.export('csv')
  expect(new URL(downloadWelding.mock.lastCall[0], 'http://localhost').searchParams.get('device_no')).toBe('1')
  expect(getWeldingWorkpieces.mock.lastCall[4]).toMatchObject({ lineId: 'weld-a', mode: 'read' })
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
    expect(getWeldingWorkpieces).toHaveBeenCalledOnce()
  }
  range.vm.$emit('update:startDate', dates.start)
  range.vm.$emit('update:endDate', dates.end)
  const pending = []
  getWeldingWorkpieces.mockImplementationOnce((_kind, query, signal) => new Promise(resolve => pending.push({ query, signal, resolve })))
  await page.submit()
  await page.submit()
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(2)
  expect(pending[0].signal.aborted).toBe(false)
  expect(page.wrapper.get('.welding-results').text()).toContain('正在更新')
  expect(page.wrapper.get('.welding-results .app-report-table').attributes('aria-busy')).toBe('false')
  expect(page.wrapper.get('button[aria-label="第 2 页"]').attributes('disabled')).toBeUndefined()
  pending[0].resolve(data(pending[0].query, '第一次刷新'))
  await flushPromises()
  await page.submit()
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(3)
  expect(getWeldingWorkpieces.mock.lastCall[4]).toMatchObject({ lineId: 'weld-a', mode: 'refresh' })
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingWorkpieces.mock.lastCall[1].page).toBe(2)
  expect(getWeldingWorkpieces.mock.lastCall[4]).toMatchObject({ lineId: 'weld-a', mode: 'read' })
})

test('daily keeps verified rows through failure and distinguishes the next empty result', async () => {
  const page = await open()
  expect(page.wrapper.text()).toContain('25 件工件')
  getWeldingWorkpieces.mockRejectedValueOnce(new Error('来源不可用'))
  await page.submit()
  expect(page.wrapper.text()).toContain('来源不可用')
  expect(page.wrapper.text()).toContain('25 件工件')
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) =>
    data(query, '空区间', { items: [], total: 0, summary: { job_count: 0, involved_part_count: 0 } }))
  await page.click('重试')
  expect(page.wrapper.text()).not.toContain('来源不可用')
  const empty = page.wrapper.get('.welding-results .report-panel-state--empty')
  expect(empty.text()).toContain('当前条件下暂无焊接工件')
  expect(empty.text()).toContain('可在上方调整日期、设备或项目。')
  expect(empty.find('button').exists()).toBe(false)
})


test('the single report update refreshes all three scopes on the current page', async () => {
  let finish
  const meta = { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2],
    report_data: { stale: true, data_as_of: '2026-09-02' } }
  getWeldingMonths.mockResolvedValueOnce({ rows: [], meta: {
    report_data: { stale: true, refresh_failed: true, data_as_of: '2026-09-02' },
  } })
  getWeldingWorkpieces.mockImplementationOnce((_kind, query) => new Promise(resolve => {
    finish = () => resolve(data(query, '首屏明细', { meta }))
  }))
  const page = await open({ ...dates, page: '2' })
  expect(getWeeklyReport).toHaveBeenCalledOnce()
  expect(getWeldingMonths).toHaveBeenCalledOnce()
  expect(page.wrapper.text()).not.toContain('首屏明细')
  finish()
  await flushPromises()
  expect(page.button('刷新')).toBeUndefined()
  expect(page.button('重试刷新')).toBeUndefined()
  getWeldingWorkpieces.mockImplementationOnce((_kind, query) => new Promise(resolve => {
    finish = () => resolve(data(query, '更新后明细'))
  }))
  await page.click('更新报表')
  expect(page.wrapper.text()).toContain('首屏明细')
  expect(getWeldingWorkpieces.mock.lastCall[1].page).toBe(2)
  expect(getWeldingWorkpieces.mock.lastCall[4].mode).toBe('refresh')
  expect(getWeeklyReport.mock.lastCall[4].mode).toBe('refresh')
  expect(getWeldingMonths.mock.lastCall[4]).toBe('refresh')
  finish()
  await flushPromises()
  expect(page.wrapper.text()).toContain('更新后明细')
  expect(page.wrapper.get('button[aria-current="page"]').attributes('aria-label')).toBe('第 2 页')
})

test('welding HTML uses the report history queue and PDF downloads after the shared archive is ready', async () => {
  createReport.mockResolvedValue({ report_id: 'welding-job', status: 'pending' })
  listReports.mockResolvedValue({ items: [], page: 1, total: 0 })
  getReportStatus.mockResolvedValue({ report_id: 'welding-job', report_type: 'welding', status: 'completed' })
  waitForReport.mockResolvedValue({ status: 'completed' })
  const page = await open({ ...dates, project_no: 'P01', device_no: '0' })
  await page.export('pdf')
  expect(waitForReport).toHaveBeenCalledWith('welding-job', expect.objectContaining({ deviceId: 'weld-a' }))
  expect(downloadReportPdf).toHaveBeenCalledWith('welding-job', expect.objectContaining({ deviceId: 'weld-a' }))
  await page.export('html')
  expect(createReport).toHaveBeenLastCalledWith({
    report_type: 'welding', report_date: dates.start, period_start: dates.start, period_end: dates.end,
    parameters: { project_no: 'P01', device_no: 0, anomalies_only: false, sort_by: 'time', descending: true },
  }, expect.objectContaining({ deviceId: 'weld-a' }))
  await vi.waitFor(() => expect(page.router.currentRoute.value.name).toBe('welding-report-history'))
  await flushPromises()
  expect(page.router.currentRoute.value.query.job).toBe('welding-job')
  expect(listReports).toHaveBeenLastCalledWith(expect.objectContaining({ force: true }))
})

test('automatically generates missing analysis for the applied range when the model is enabled', async () => {
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => {
    const report = data(query)
    return { ...report, meta: { ...report.meta, analysis_enabled: true } }
  })
  analyzeWelding.mockResolvedValueOnce(weldingAnalysis('自动生成的区间分析'))
  const page = await open({ ...dates, project_no: 'P01' })
  expect(analyzeWelding).toHaveBeenCalledOnce()
  expect(analyzeWelding).toHaveBeenCalledWith('jobs', expect.objectContaining({ ...dates, project_no: 'P01' }),
    '当前明细', expect.any(AbortSignal), 'weld-a')
  expect(page.wrapper.get('.analysis-panel').text()).toContain('自动生成的区间分析')
})
