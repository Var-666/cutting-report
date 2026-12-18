// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import type { EChartsOption } from 'echarts'
import { init } from 'echarts/core'
import { NConfigProvider } from 'naive-ui'
import { createPinia, disposePinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { h, onUnmounted, reactive } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { resetDeviceContext, selectDevice, setDeviceCatalog } from '@/api/deviceContext'
import { reportCache } from '@/api/reportCache'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'
import { useAppStore } from '@/store/modules/app'
import AdminHomeView from '@/views/AdminHomeView.vue'
import { cuttingLine, deferred } from '../../fixtures/type-fixtures'

function chartStub() {
  return { setOption: vi.fn<(option: EChartsOption) => void>(), resize: vi.fn(), dispose: vi.fn() }
}
const charts = new Map<Element, ReturnType<typeof chartStub>>()
vi.mock('echarts/core', async importOriginal => ({
  ...await importOriginal<typeof import('echarts/core')>(),
  init: vi.fn((element: Element) => {
    const chart = chartStub()
    charts.set(element, chart)
    return chart
  }),
}))

const productionPath = '/api/v1/leadership-report'
const energyPath = '/api/v1/energy-report/month'
const snapshot = { data_as_of: '2026-10-23' }
const json = (data: unknown) => Response.json({ success: true, data })
const failure = (detail: string) => Response.json({ detail }, { status: 500 })
const noComparison = { comparison_metrics: { task_count: null, cut_length_m: null, work_time_seconds: null } }
const scenario = {
  production: (): Response | Promise<Response> => json({ ...noComparison, snapshot, current_month_total: { task_count: 0 }, daily_records: [] }),
  energy: (): Response | Promise<Response> => json({ rows: [], summary: {} }),
}
const requests: Array<{ url: URL; signal?: AbortSignal | null }> = []
const requestsFor = (path: string) => requests.filter(({ url }) => url.pathname === path)

enableAutoUnmount(afterEach)
beforeEach(() => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  charts.clear()
  vi.mocked(init).mockClear()
  requests.length = 0
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    requests.push({ url, signal: options?.signal })
    if (url.pathname === productionPath) return scenario.production()
    if (url.pathname === energyPath) return scenario.energy()
    if (url.pathname === '/api/v1/alarms/status') return json({ enabled: false })
    if (url.pathname === '/api/v1/alarms/incidents') return json([])
    if (url.pathname.endsWith('/cancel') && options?.method === 'POST') return json({})
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
})
afterEach(() => {
  vi.useRealTimers()
  resetDeviceContext()
  reportCache.clear()
})

async function open({ reducedMotion = true } = {}) {
  vi.setSystemTime(new Date('2026-10-23T01:00:00Z'))
  let resize: (() => void) | undefined
  const disconnected = vi.fn()
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) { resize = callback }
    observe() {}
    disconnect() { disconnected() }
  })
  const pinia = createPinia()
  const app = useAppStore(pinia)
  app.reducedMotion = reducedMotion
  const colors = reactive({ primaryColor: '#113399', successColor: '#338811' })
  const paths = ['/', '/admin/alarms', ...['leadership', 'workshop', 'equipment'].map(name => `/admin/reports/${name}`)]
  const router = createRouter({ history: createMemoryHistory(), routes: paths.map(path => ({ path, component: AdminHomeView })) })
  await router.push('/')
  const wrapper = mount({
    setup() { onUnmounted(() => disposePinia(pinia)) },
    render: () => h(NConfigProvider, { themeOverrides: { common: { ...colors } } }, { default: () => h(AdminHomeView) }),
  }, { global: { plugins: [router, pinia] } })
  await flushPromises()
  return {
    wrapper, colors, app, resize: () => { assert.ok(resize); resize() }, disconnected,
    card: (title: string) => {
      const card = wrapper.findAllComponents(HomeKpiCard).find(card => card.props('title') === title)
      assert.ok(card, title)
      return card
    },
    chart: (label: string) => {
      const entry = [...charts.entries()].find(([element]) => element.getAttribute('aria-label')?.includes(label))
      assert.ok(entry, label)
      return entry[1]
    },
  }
}

test('production renders before the meter reply; theme and reduced motion redraw existing charts', async () => {
  const production = deferred<Response>()
  const meter = deferred<Response>()
  vi.spyOn(scenario, 'production').mockReturnValue(production.promise)
  vi.spyOn(scenario, 'energy').mockReturnValue(meter.promise)
  const home = await open({ reducedMotion: false })
  expect(home.card('本月任务').props('loading')).toBe(true)
  expect(home.wrapper.get('[aria-label="电耗"]').get('[role="status"]').text()).toBe('')
  const metrics = { task_count: 232, cut_length_m: 9714.2, work_time_seconds: 78390 }
  production.resolve(json({ ...noComparison, snapshot, active_day_count: 1, current_month_total: metrics,
    daily_records: [{ period_start: '2026-10-01', ...metrics }] }))
  await flushPromises()
  expect(home.card('本月任务').attributes('aria-label')).toBe('本月任务：232 项')
  expect(home.card('设备工时').attributes('aria-label')).toBe('设备工时：21 小时 46分')
  expect(home.wrapper.get('[aria-label="电耗"]').find('[role="status"]').exists()).toBe(true)
  const trend = home.chart('切割长度')
  const status = home.chart('生产日状态')
  home.resize()
  expect(trend.resize).toHaveBeenCalledOnce()
  expect(status.resize).toHaveBeenCalledOnce()
  const statusSeries = status.setOption.mock.lastCall?.[0].series
  assert.ok(Array.isArray(statusSeries) && statusSeries[0].type === 'pie')
  expect(statusSeries[0].data?.[0]).toEqual({ name: '生产日', value: 1 })
  expect(trend.setOption.mock.lastCall?.[0].color).toEqual(['#113399', '#338811'])
  Object.assign(home.colors, { primaryColor: '#116699', successColor: '#117722' })
  home.app.reducedMotion = true
  await flushPromises()
  expect(trend.setOption.mock.lastCall?.[0]).toMatchObject({ color: ['#116699', '#117722'], animationDuration: 0 })
  expect(requestsFor(productionPath)).toHaveLength(1)
  expect(init).toHaveBeenCalledTimes(2)
  meter.resolve(json({ rows: [], summary: {}, energy_connected: false }))
  await flushPromises()
  expect(home.wrapper.get('[aria-label="电耗"]').find('[role="status"]').exists()).toBe(false)
  expect(home.wrapper.get('[aria-label="电耗"]').text()).toContain('暂未接入')
})

test('production failure leaves alarm status visible with real quick links', async () => {
  vi.spyOn(scenario, 'production').mockReturnValue(failure('生产数据读取失败'))
  const { wrapper, card } = await open()
  expect(wrapper.get('[role="alert"]').text()).toContain('生产统计未能更新')
  expect(wrapper.text()).toContain('告警监控未启用')
  expect(card('本月任务').text()).toContain('暂无数据')
  expect(wrapper.find('[aria-label="正在获取能耗数据"]').exists()).toBe(false)
  expect(wrapper.get('nav[aria-label="核心报表快速入口"]').findAll('a').map(link => [link.text(), link.attributes('href')]))
    .toEqual([['领导报表', '/admin/reports/leadership'], ['车间报表', '/admin/reports/workshop'], ['设备报表', '/admin/reports/equipment']])
})

test('retry reloads only the failed meter module and distinguishes measured zero from unknown work time', async () => {
  vi.spyOn(scenario, 'production').mockReturnValue(json({ snapshot,
    ...noComparison, current_month_total: { task_count: 1, cut_length_m: 0, work_time_seconds: null } }))
  const meter = vi.spyOn(scenario, 'energy').mockReturnValueOnce(failure('能源接口不可用'))
  const { wrapper, card } = await open()
  const retry = wrapper.get('[role="alert"] button')
  expect(wrapper.get('[role="alert"]').text()).toContain('能耗未能更新')
  expect(card('设备工时').text()).toContain('暂无数据')
  meter.mockReturnValue(json({ summary: { electricity: { value: 0 } } }))
  await retry.trigger('click')
  await retry.trigger('click')
  await flushPromises()
  expect(wrapper.get('[aria-label="电耗"]').text()).toContain('0.0')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(requestsFor(productionPath)).toHaveLength(1)
  expect(requestsFor(energyPath).map(({ url }) => url.searchParams.get('refresh'))).toEqual([null, 'true'])
})

test('a cold placeholder remains in preparation and leaving aborts the active production poll', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const poll = deferred<Response>()
  vi.spyOn(scenario, 'production').mockReturnValueOnce(json({
    ...noComparison, current_month_total: { task_count: 0 }, snapshot: { stale: true, refreshing: true, data_as_of: null },
  })).mockReturnValueOnce(poll.promise)
  const { wrapper, card } = await open()
  expect(card('本月任务').props('loading')).toBe(true)
  expect(card('本月任务').props('value')).toBeNull()
  expect(init).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(5000)
  const polling = requestsFor(productionPath)
  expect(polling).toHaveLength(2)
  expect(polling[1].url.searchParams.get('refresh')).toBeNull()
  wrapper.unmount()
  expect(polling[1].signal?.aborted).toBe(true)
  poll.resolve(json({ ...noComparison, current_month_total: { task_count: 8 }, snapshot }))
  await flushPromises()
  expect(init).not.toHaveBeenCalled()
})

test('daily records keep chronological values and the KPI comparisons use the prior period independently', async () => {
  vi.spyOn(scenario, 'production').mockReturnValue(json({
    snapshot,
    current_month_total: { task_count: 25, cut_length_m: 50, work_time_seconds: 39600 },
    comparison_metrics: { task_count: 25, cut_length_m: -50, work_time_seconds: 10 }, active_day_count: 3,
    comparison_total: { task_count: 20, cut_length_m: 100, work_time_seconds: 36000 },
    daily_records: [
      { period_start: '2026-10-03', task_count: 10, cut_length_m: 5, work_time_seconds: 7200 },
      { period_start: '2026-10-01', task_count: 4, cut_length_m: 20, work_time_seconds: 3600 },
      { period_start: '2026-10-02', task_count: 1, cut_length_m: 10, work_time_seconds: null },
    ],
  }))
  const { card, chart, wrapper } = await open()
  expect(card('本月任务').props('series')).toEqual([4, 1, 10])
  expect(card('本月任务').find('[aria-label="↑ 25% 较上月"]').exists()).toBe(true)
  expect(card('切割长度').find('[aria-label="↓ 50% 较上月"]').exists()).toBe(true)
  expect(card('设备工时').find('[aria-label="↑ 10% 较上月"]').exists()).toBe(true)
  expect(chart('切割长度').setOption.mock.lastCall?.[0]).toMatchObject({
    series: [{ data: ['20.0', '10.0', '5.0'] }, { data: ['1.0', null, '2.0'] }],
  })
  expect(wrapper.find('#insights-card-title').exists()).toBe(false)
})

test.each([
  [100.01, 100, 0.01, '↑ <0.1% 较上月'],
  [99.99, 100, -0.01, '↓ <0.1% 较上月'],
  [100, 100, 0, '与上月持平'],
  [0, 100, -100, '↓ 100% 较上月'],
  [10, 0, null, '暂无上月对比'],
  [10, null, null, '暂无上月对比'],
])('cut length %s compared with %s (%s percent) shows %s', async (cut_length_m, previous, percent, expected) => {
  vi.spyOn(scenario, 'production').mockReturnValue(json({ snapshot,
    comparison_metrics: { cut_length_m: percent }, active_day_count: 1,
    current_month_total: { task_count: 1, cut_length_m }, comparison_total: { cut_length_m: previous } }))
  const { card } = await open()
  expect(card('切割长度').find(`[aria-label="${expected}"]`).exists()).toBe(true)
})

test.each(['Cutter02', 'Cutter03'])('%s uses the same home, report links and device-scoped reads', async id => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: ['Cutter01', 'Cutter02', 'Cutter03'].map(cuttingLine) })
  selectDevice(id)
  vi.spyOn(scenario, 'energy').mockReturnValue(json({ rows: [], summary: {}, energy_connected: false }))
  const { wrapper, card } = await open()
  expect(card('本月任务').exists()).toBe(true)
  expect(wrapper.get('[aria-label="电耗"]').text()).toContain('暂未接入')
  expect(wrapper.get('nav[aria-label="核心报表快速入口"]').findAll('a').map(link => link.attributes('href')))
    .toEqual(['/admin/reports/leadership', '/admin/reports/workshop', '/admin/reports/equipment'])
  for (const path of [productionPath, energyPath, '/api/v1/alarms/status']) {
    expect(requestsFor(path).map(({ url }) => url.searchParams.get('device_id'))).toEqual([id])
  }
})
