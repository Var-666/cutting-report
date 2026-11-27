// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NInput } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import { downloadWelding, getWeldingReport } from '../src/api/welding'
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
}))
vi.mock('../src/api/reportDates', async importOriginal => ({
  ...await importOriginal(), reportToday: () => '2026-10-26',
}))

const dates = { start: '2026-09-01', end: '2026-09-02' }
const line = (id, enabled = true) => ({ id, type: 'welding', name: id, enabled })
const data = (query, label = '当前明细', options = {}) => ({
  query, data_version: label, summary: { job_count: 3 }, total: 25, items: [{ production_date: query.start, project_no: 'P01', project_name: label, project_status: 'linked', weld_length_m: 18, involved_part_count: 2 }],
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

test('the production page shows a single date and project table with four metrics', async () => {
  const { wrapper, router } = await open({ ...dates, device_no: '0' })
  const table = wrapper.get('table')
  expect(wrapper.findAll('table')).toHaveLength(1)
  expect(table.findAll('thead th').map(cell => cell.text())).toEqual([
    '生产日期', '项目号', '项目名称', '焊接长度(m)', '焊接时间(h)', '焊接件数', '等待时长(h)',
  ])
  expect(table.findAll('tbody td').map(cell => cell.text())).toEqual([
    '2026年09月01日', 'P01', '当前明细', '18.000', '待核实', '2', '待核实',
  ])
  await router.push('/admin/welding/reports/parts?start=2026-09-03&end=2026-09-04&project_no=P2&page=3')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/admin/welding/reports')
  expect(getWeldingReport.mock.lastCall[1]).toMatchObject({ project_no: 'P2', page: 1, group_by_project: true })
})

test('the optional daily trend follows the applied query and reads days beyond the current page', async () => {
  getWeldingReport.mockImplementation(async (_kind, query) => data(query, '当前明细', {
    daily: query.project_no === 'P02' ? [] : [
      { production_date: dates.start, weld_length_m: 18, involved_part_count: 2, job_count: 7 },
      { production_date: dates.end, weld_length_m: 30, involved_part_count: 0, job_count: 3 },
    ],
  }))
  const page = await open()
  expect(page.button('查看趋势图').attributes('aria-expanded')).toBe('false')
  expect(page.wrapper.findComponent(WeldingChart).exists()).toBe(false)
  await page.click('查看趋势图')
  const chart = page.wrapper.getComponent(WeldingChart)
  expect(chart.props('option').series.map(series => [series.name, series.data])).toEqual([
    ['焊接长度', [18, 30]], ['焊接件数', [2, 0]],
  ])
  expect(getWeldingReport).toHaveBeenCalledOnce()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  expect(chart.props('option').series[1].data).toEqual([2, 0])
  await page.submit()
  expect(page.wrapper.text()).toContain('当前条件暂无趋势数据')
  expect(page.wrapper.findComponent(WeldingChart).exists()).toBe(false)
  await page.click('收起趋势图')
  expect(page.button('查看趋势图').attributes('aria-expanded')).toBe('false')
  expect(page.wrapper.findAll('table')).toHaveLength(1)
})

test('opening a production date loads only its jobs with the applied device and project', async () => {
  const page = await open({ ...dates, device_no: '0', project_no: 'P01' })
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('未提交的项目')
  let finish
  getWeldingReport.mockImplementationOnce((_kind, query) => new Promise(resolve => {
    finish = () => resolve(data(query, '当日作业', {
      total: 11,
      items: [{ id: 11, start_time: `${query.start} 08:18:00`, end_time: `${query.start} 08:30:00`, serial_number: 'SERIAL-11',
        device_no: 0, robot_no: 2, weld_type_label: '立焊', weld_length_m: 4.5,
        working_hours: 0.2, state_label: '待确认（1）', quality_reasons: [] }],
    }))
  }))
  await page.wrapper.get('button[aria-label="查看2026年09月01日的焊接作业明细"]').trigger('click')
  await flushPromises()
  const drawer = page.wrapper.get('[aria-label="当日焊接作业明细"]')
  expect(drawer.text()).toContain('正在读取当日焊接作业')
  expect(getWeldingReport.mock.lastCall).toEqual([
    'jobs', { start: dates.start, end: dates.start, device_no: 0, project_no: 'P01', page_size: 10, page: 1 },
    expect.any(AbortSignal), false, { lineId: 'weld-a', mode: 'read' },
  ])
  finish()
  await flushPromises()
  expect(drawer.text()).toContain('设备 0 · 项目 P01 · 11 条作业')
  expect(drawer.text()).toContain('SERIAL-11')
  expect(drawer.text()).toContain('4.500')
  await page.click('作业详情')
  expect(drawer.text()).toContain('工艺与作业产出')
  expect(drawer.text()).toContain('08:18')
  await page.click('返回当日作业明细')
  getWeldingReport.mockRejectedValueOnce(new Error('来源暂不可用'))
  await drawer.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(drawer.text()).toContain('来源暂不可用')
  expect(drawer.text()).toContain('SERIAL-11')
  getWeldingReport.mockImplementationOnce(async (_kind, query) => data(query, '空', { total: 0, items: [] }))
  await page.click('重试')
  expect(getWeldingReport.mock.lastCall[1]).toMatchObject({ start: dates.start, end: dates.start, project_no: 'P01', page: 2 })
  expect(drawer.text()).toContain('暂无数据')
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
  await page.select('设备', 2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingReport.mock.lastCall).toEqual(['daily', expect.objectContaining({ device_no: 1, group_by_project: true }), expect.any(AbortSignal), false, { lineId: 'weld-a', mode: 'poll' }])
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  expect(page.wrapper.text()).toContain('36 条记录')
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
  expect(getWeldingReport.mock.lastCall[4]).toEqual({ lineId: 'weld-a', mode: 'refresh' })
  const filters = new URL(downloadWelding.mock.lastCall[0], 'http://localhost').searchParams
  expect(filters.get('group_by_project')).toBe('true')
  expect(filters.get('report_type')).toBe('daily')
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
  pending[0].resolve(data(pending[0].query, '第一次刷新'))
  await flushPromises()
  await page.submit()
  expect(getWeldingReport).toHaveBeenCalledTimes(3)
  expect(getWeldingReport.mock.lastCall[4]).toEqual({ lineId: 'weld-a', mode: 'refresh' })
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingReport.mock.lastCall[1].page).toBe(2)
  expect(getWeldingReport.mock.lastCall[4]).toEqual({ lineId: 'weld-a', mode: 'read' })
})

test('daily keeps verified rows through failure and distinguishes the next empty result', async () => {
  const page = await open()
  expect(page.wrapper.text()).toContain('25 条记录')
  getWeldingReport.mockRejectedValueOnce(new Error('来源不可用'))
  await page.submit()
  expect(page.wrapper.text()).toContain('来源不可用')
  expect(page.wrapper.text()).toContain('25 条记录')
  getWeldingReport.mockImplementationOnce(async (_kind, query) =>
    data(query, '空区间', { items: [], total: 0, summary: { job_count: 0 } }))
  await page.click('重试')
  expect(page.wrapper.text()).not.toContain('来源不可用')
  expect(page.wrapper.text()).toContain('暂无数据')
})
