// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NRadioButton, NRadioGroup } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ref } from 'vue'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import { reportCache } from '@/api/reportCache'
import { useCuttingFileBrowser } from '@/composables/useCuttingFileBrowser'
import { useAppStore } from '@/store/modules/app'
import AdminHomeView from '@/views/AdminHomeView.vue'
import AlarmCenterView from '@/views/AlarmCenterView.vue'
import { cuttingFile, cuttingLine, deferred } from '../../fixtures/type-fixtures'

vi.mock('echarts/core', async importOriginal => ({
  ...await importOriginal<typeof import('echarts/core')>(),
  init: () => ({ setOption() {}, resize() {}, dispose() {} }),
}))

const status = { enabled: true, worker_running: true, machine_nos: [] }
const json = (data: unknown) => Response.json({ success: true, data })
const failure = (detail: string) => Response.json({ detail }, { status: 500 })
const alarmStatus = '/api/v1/alarms/status'
const alarmCenter = '/api/v1/alarm-center'
const centerResponse = (incidents: unknown = { items: [], page: 1, severity_counts: {} },
  reports: unknown = { items: [], page: 1 }, monitor = status) => json({
  monitors: [{ device_id: 'Cutter01', name: 'Cutter01', status: monitor }], incidents, reports, latest_model_report: null,
})
const leadership = '/api/v1/leadership-report'
const energy = '/api/v1/energy-report/month'
const files = '/api/v1/cutting/files'
const requests: { url: URL; signal?: AbortSignal | null }[] = []
const reads = (path: string) => requests.filter(request => request.url.pathname === path)
const overrides = new Map<string, (params: URLSearchParams) => Response | Promise<Response>>()

enableAutoUnmount(afterEach)
beforeEach(() => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  requests.length = 0
  overrides.clear()
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    requests.push({ url, signal: options?.signal })
    const override = overrides.get(url.pathname)
    if (override) return override(url.searchParams)
    if (url.pathname === '/api/v1/configuration/alarm-reports') return json({ enabled: true })
    if (url.pathname === alarmStatus) return json(status)
    if (url.pathname === alarmCenter) return centerResponse()
    if (url.pathname === energy) return json({ summary: {} })
    if (['/api/v1/alarms/incidents', '/api/v1/alarms/reports'].includes(url.pathname)) return json([])
    if (url.pathname.endsWith('/cancel') && options?.method === 'POST') return json({})
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
})
afterEach(() => {
  resetDeviceContext()
  reportCache.clear()
})

function directoryQuery(listFiles: (params: URLSearchParams) => Response | Promise<Response>) {
  overrides.set(files, listFiles)
  const state = useCuttingFileBrowser({ pageActive: ref(true), systemStatus: ref(null), isDispatching: () => false, initialScope: { projectId: '' }, rememberScope() {}, notice: ref(''), showNotice() {} })
  state.selectedProject.value = { project_id: 'P1', project_name: 'P1', ship_no: null }
  state.selectedCatalog.value = { catalog_id: 'old', title: 'Old' }
  state.rows.value = [cuttingFile('old', 'old.gen')]
  state.total.value = 40
  return state
}

test('switching directories clears old files immediately and failure cannot restore them', async () => {
  const pending = deferred<Response>()
  const page = directoryQuery(() => pending.promise)
  const request = page.selectCatalog({ catalog_id: 'new', title: 'New' })
  assert.equal(page.selectedCatalog.value?.catalog_id, 'new')
  assert.equal(page.rows.value.length, 0)
  assert.equal(page.total.value, 0)
  assert.equal(page.loading.value, true)
  pending.resolve(failure('PDM unavailable'))
  await request
  assert.equal(page.rows.value.length, 0)
  assert.equal(page.fileError.value, 'PDM unavailable')
  assert.equal(page.loading.value, false)
})

test('file pagination uses applied search until query submission and keeps data on failure', async () => {
  let rejectQuery = false
  const page = directoryQuery(query => {
    if (rejectQuery) return failure('offline')
    return json({ items: [{ document_no: `${query.get('keyword') || 'all'}.gen` }], total: 40 })
  })
  const calls = () => reads(files).map(request => request.url.searchParams.get('keyword') ?? '')
  page.fileKeyword.value = 'draft'
  await page.changePage(2)
  assert.equal(calls()[0], '')
  assert.equal(page.appliedFileKeyword.value, '')
  assert.equal(page.page.value, 2)
  await page.applyFileSearch()
  assert.equal(calls()[1], 'draft')
  assert.equal(page.appliedFileKeyword.value, 'draft')
  assert.equal(page.page.value, 1)
  page.fileKeyword.value = 'unsubmitted'
  rejectQuery = true
  await page.changePage(2)
  assert.equal(calls()[2], 'draft')
  assert.equal(page.page.value, 1)
  assert.equal(page.rows.value[0].document_no, 'draft.gen')
  assert.equal(page.fileError.value, 'offline')
  rejectQuery = false
  await page.changePage(2)
  assert.equal(page.page.value, 2)
  assert.equal(page.fileError.value, '')
})

function mountAlarm() {
  return mount(AlarmCenterView, { global: { components: { NButton, NRadioButton, NRadioGroup } } })
}

test('alarm pagination commits new pages only after success and retains results on failure', async () => {
  let fail = false
  overrides.set(alarmCenter, query => {
    const page = Number(query.get('incident_page'))
    if (fail) return failure('监控数据暂不可用')
    const report = Number(query.get('report_page'))
    return centerResponse({
      items: [{ incident_id: `i${page}`, alarm_desc: `告警第${page}页`, status: 'open', severity: 'warning' }],
      page, total: 30, page_count: 3, severity_counts: {},
    }, {
      items: [{ report_id: `r${report}`, pdf_filename: `告警文件第${report}页.pdf`, incident_ids: [], status: 'completed' }],
      page: report, total: 20, page_count: 2,
    })
  })
  const wrapper = mountAlarm()
  await flushPromises()
  fail = true
  const events = wrapper.get('[aria-label="切割机告警事件"]')
  const reports = wrapper.get('[aria-label="实体告警报告"]')
  await events.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('监控数据暂不可用')
  expect(events.text()).toContain('告警第1页')
  expect(reports.text()).toContain('告警文件第1页')
  expect(events.get('button[aria-current="page"]').attributes('aria-label')).toBe('第 1 页')

  fail = false
  await events.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  await reports.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(events.text()).toContain('告警第2页')
  expect(reports.text()).toContain('告警文件第2页')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

test('a failed open-only filter never shows closed rows as current alarms', async () => {
  overrides.set(alarmCenter, query => query.get('status') === 'open' ? failure('告警读取失败') : centerResponse({
    items: [{ incident_id: 'closed', alarm_desc: '已恢复告警', status: 'closed', severity: 'warning' }],
    page: 1, total: 1, page_count: 1, severity_counts: {},
  }))
  const wrapper = mountAlarm()
  await flushPromises()
  expect(wrapper.findAll('.alarm-name')).toHaveLength(1)
  await wrapper.get('.alarm-status-filter').trigger('click')
  await flushPromises()
  expect(wrapper.get('.alarm-status-filter').attributes('aria-pressed')).toBe('true')
  expect(wrapper.findAll('.alarm-name')).toHaveLength(0)
  expect(wrapper.get('[role="alert"]').text()).toContain('告警读取失败')
})

test('an initial alarm failure shows unknown states and retry shows a successful empty result', async () => {
  overrides.set(alarmCenter, vi.fn<() => Response>().mockReturnValueOnce(failure('监控源离线')).mockImplementation(() => centerResponse()))
  const wrapper = mountAlarm()
  await flushPromises()
  expect(wrapper.text()).toContain('状态未知')
  expect(wrapper.text()).toContain('告警事件读取失败')
  expect(wrapper.text()).toContain('告警报告读取失败')
  expect(wrapper.text()).not.toContain('状态正常')
  expect(wrapper.text()).not.toContain('暂无实体告警报告')
  await wrapper.get('[role="alert"]').get('button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('运行中')
  expect(wrapper.text()).toContain('当前筛选下暂无告警')
  expect(wrapper.text()).toContain('暂无实体告警报告')
  expect(wrapper.text()).not.toContain('状态未知')
})

test('an empty alarm list preserves the disabled monitoring status', async () => {
  overrides.set(alarmCenter, () => centerResponse(undefined, undefined, { enabled: false, worker_running: false, machine_nos: [] }))
  const wrapper = mountAlarm()
  await flushPromises()
  expect(wrapper.text()).toContain('未启用')
  expect(wrapper.text()).toContain('当前筛选下暂无告警')
  expect(wrapper.text()).toContain('监控服务状态见页头')
  expect(wrapper.text()).not.toContain('系统将持续监控')
})

test('home overview retries only the failed data and clears its error after recovery', async () => {
  overrides.set(leadership, vi.fn<() => Response>().mockReturnValueOnce(failure('生产源离线')).mockImplementation(() =>
    json({ current_month_total: { task_count: 7 }, active_day_count: 1, comparison_metrics: {}, snapshot: {}, daily_records: [] })))
  const pinia = createPinia()
  useAppStore(pinia).reducedMotion = true
  const wrapper = mount(AdminHomeView, { global: { plugins: [pinia], stubs: { RouterLink: true } } })
  await flushPromises()
  expect(wrapper.text()).toContain('生产统计未能更新')
  expect(wrapper.text()).not.toContain('生产源离线')
  const retry = wrapper.findAll('button').find(button => button.text() === '重试失败项目')
  if (!retry) throw new Error('Retry button is missing')
  await retry.trigger('click')
  await flushPromises()
  expect(reads(leadership)).toHaveLength(2)
  expect(reads(energy)).toHaveLength(1)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('重试失败项目')
})

test('the open incident filter queries the full server scope and returns to page one', async () => {
  overrides.set(alarmCenter, query => {
    const status = query.get('status') ?? ''
    const page = Number(query.get('incident_page'))
    return centerResponse({
      items: [{
        incident_id: `${status}-${page}`, alarm_desc: status === 'open' ? '整线未关闭事件' : `常规查询第${page}页`,
        status: status || 'closed', severity: 'critical',
      }],
      page, total: 30, page_count: 3, open_count: 13, severity_counts: {},
    })
  })
  const wrapper = mountAlarm()
  await flushPromises()
  await wrapper.get('[aria-label="切割机告警事件"] button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('常规查询第2页')
  const toggle = wrapper.findAll('button').find(button => button.text().includes('当前异常'))
  assert.ok(toggle)
  expect(toggle.attributes('aria-pressed')).toBe('false')
  await toggle.trigger('click')
  await flushPromises()
  expect(toggle.attributes('aria-pressed')).toBe('true')
  expect(reads(alarmCenter).map(({ url }) => [url.searchParams.get('status'), url.searchParams.get('incident_page')]))
    .toEqual([[null, '1'], [null, '2'], ['open', '1']])
  expect(wrapper.text()).toContain('整线未关闭事件')
  expect(wrapper.text()).not.toContain('常规查询第2页')
  expect(wrapper.get('[aria-label="切割机告警事件"] button[aria-current="page"]').attributes('aria-label')).toBe('第 1 页')
})

test('alarm polling waits for its current result and aborts the batch on leaving', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  try {
    const pending = deferred<Response>()
    overrides.set(alarmCenter, vi.fn<() => Response | Promise<Response>>()
      .mockReturnValueOnce(centerResponse()).mockReturnValueOnce(pending.promise))
    const wrapper = mountAlarm()
    await flushPromises()
    expect(reads(alarmCenter)).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(reads(alarmCenter)).toHaveLength(2)
    const { signal } = reads(alarmCenter)[1]
    const busy = wrapper.get<HTMLButtonElement>('button[aria-busy="true"]')
    expect(busy.element.disabled).toBe(true)
    await busy.trigger('click')
    await vi.advanceTimersByTimeAsync(120_000)
    expect(reads(alarmCenter)).toHaveLength(2)
    wrapper.unmount()
    expect(signal?.aborted).toBe(true)
    pending.resolve(centerResponse())
    await flushPromises()
    await vi.advanceTimersByTimeAsync(120_000)
    expect(reads(alarmCenter)).toHaveLength(2)
  } finally {
    vi.useRealTimers()
  }
})
