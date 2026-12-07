// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDatePicker, NDialogProvider } from 'naive-ui'
import { afterEach, expect, test, vi } from 'vitest'
import { KeepAlive, h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import { reportCache } from '../src/api/reportCache'
import AnalysisPanel from '../src/components/AnalysisPanel.vue'
import AppDatePicker from '../src/components/AppDatePicker.vue'
import AppSelect from '../src/components/AppSelect.vue'
import StandardReportQuery from '../src/components/StandardReportQuery.vue'
import MyConfirmedTasksPanel from '../src/components/workshop/MyConfirmedTasksPanel.vue'
import { setupSoybeanComponents } from '../src/vendor/soybean-admin/components'
import WorkshopView from '../src/views/WorkshopView.vue'
import { stubTableLayout } from './table-layout-fixture.mjs'

const calendar = vi.hoisted(() => ({ today: '2026-09-30' }))
vi.mock('../src/api/reportDates', async importOriginal => ({
  ...await importOriginal(), reportToday: () => calendar.today,
}))

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.useRealTimers()
  calendar.today = '2026-09-30'
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
  reportCache.clear()
  resetDeviceContext()
})

const stamp = '2026-09-30'
const response = data => Response.json({ success: true, data })
const report = { report_date: stamp, period_start: stamp, period_end: stamp, item_count: 1, confirmed_count: 0 }
const linked = { start: stamp, end: stamp, task_line: 'Cutter01', task: 'task-8', project: '已查询工程', confirmation: 'confirmed', page: '2' }
const taskResult = (program_no, page = 1) => ({
  report, items: [{ task_id: 'task-8', program_no, project_code: '已查询工程', production_date: stamp }],
  total: 12, page, page_size: 10, project_names: ['已查询工程', '未查询工程'], confirmed_count: 0,
  worker_summaries: [], analysis_source_version: 'workshop-version',
})

async function open(mode, fetchResponse, query = mode === 'worker' ? {} : linked) {
  stubTableLayout()
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{ id: 'Cutter01' }] })
  const calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel') || url.pathname === '/api/v1/operations/browser') return Response.json({})
    const call = { path: url.pathname, query: url.searchParams, method: init?.method ?? 'GET', signal: init?.signal,
      body: init?.body && JSON.parse(init.body) }
    calls.push(call)
    return fetchResponse(call)
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/workshop', name: 'workshop-report', component: WorkshopView,
      props: { mode, user: { user_id: 'workshop-user', display_name: '当前工人', role: mode === 'worker' ? 'worker' : 'admin' } } },
    { path: '/other', component: { render: () => h('p', '其他页面') } },
  ] })
  await router.push({ path: '/workshop', query })
  const wrapper = mount({ render: () => h(NDialogProvider, {}, { default: () => h(RouterView, {}, {
    default: ({ Component }) => h(KeepAlive, {}, { default: () => Component }),
  }) }) }, {
    global: { plugins: [router, { install: setupSoybeanComponents }], components: { AppSelect, AppDatePicker },
      stubs: { AnalysisPanel: true, WorkshopStructureCharts: true, teleport: true } },
  })
  await flushPromises()
  return { wrapper, calls, router }
}

async function openExport(wrapper) {
  await wrapper.findAll('button[aria-haspopup="dialog"]').find(button => button.text() === '导出报表').trigger('click')
  return wrapper.get('[aria-label="导出车间报表"]')
}

test('worker synchronizes the selected production day once and automatic polling only reads tasks', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  let reads = 0
  const { wrapper, calls } = await open('worker', ({ path }) => {
    if (path === '/api/v1/workshop/latest-date') return response({ report_date: stamp })
    if (path === '/api/v1/workshop/reports') return response(report)
    if (path === '/api/v1/workshop/tasks') return response(taskResult(['同步前', '同步后', '后台刷新'][reads++]))
    throw new Error(`Unexpected request ${path}`)
  })
  expect(calls.map(call => [call.method, call.path])).toEqual([
    ['GET', '/api/v1/workshop/latest-date'], ['GET', '/api/v1/workshop/tasks'],
    ['POST', '/api/v1/workshop/reports'], ['GET', '/api/v1/workshop/tasks'],
  ])
  expect(calls[2].body).toEqual({ report_date: stamp })
  expect(calls[2].signal).toBeInstanceOf(AbortSignal)
  expect(wrapper.text()).toContain('同步后')
  await vi.advanceTimersByTimeAsync(5000)
  expect(calls.slice(4).map(call => [call.method, call.path])).toEqual([['GET', '/api/v1/workshop/tasks']])
  expect(calls[4].query.get('report_date')).toBe(stamp)
  expect(wrapper.text()).toContain('后台刷新')
})

test('worker can submit a historical production date before its daily report is loaded', async () => {
  const previousDate = '2026-09-27'
  const historic = taskResult('历史切割任务')
  historic.report = { ...report, report_date: previousDate, period_start: previousDate, period_end: previousDate }
  historic.items[0].production_date = previousDate
  let generated = false
  const { wrapper, calls } = await open('worker', ({ path, query, body }) => {
    if (path === '/api/v1/workshop/latest-date') return response({ report_date: stamp })
    if (path === '/api/v1/workshop/reports') {
      if (body.report_date !== previousDate) return response(report)
      generated = true
      return response(historic.report)
    }
    if (path === '/api/v1/workshop/tasks') {
      if (query.get('report_date') !== previousDate) return response(taskResult('最近切割任务'))
      return response(generated ? historic : { ...historic, report: null, items: [], total: 0 })
    }
    throw new Error(`Unexpected request ${path}`)
  })
  expect(wrapper.text()).toContain('最近切割任务')
  wrapper.getComponent(NDatePicker).vm.$emit('update:formatted-value', previousDate)
  await wrapper.vm.$nextTick()

  const form = wrapper.get('form.workshop-filters')
  expect(form.get('button[type="submit"]').element.disabled).toBe(false)
  await form.trigger('submit')
  await flushPromises()

  expect(calls.filter(call => call.path === '/api/v1/workshop/reports').at(-1).body).toEqual({ report_date: previousDate })
  expect(wrapper.text()).toContain('历史切割任务')
  expect(wrapper.text()).not.toContain('最近切割任务')
})

test('worker sees a saved historical report after a refresh failure and can query a new date', async () => {
  const savedDate = '2026-09-27'
  const newDate = '2026-09-26'
  const { wrapper, calls } = await open('worker', ({ path, query, body }) => {
    if (path === '/api/v1/workshop/latest-date') return response({ report_date: stamp })
    if (path === '/api/v1/workshop/reports') {
      if (body.report_date === savedDate) return Response.json({ detail: '生产源暂不可用' }, { status: 503 })
      return response(report)
    }
    if (path === '/api/v1/workshop/tasks') {
      const date = query.get('report_date')
      const data = taskResult(date === savedDate ? '已保存的历史任务' : '新日期任务')
      return response({ ...data, report: { ...report, report_date: date } })
    }
    throw new Error(`Unexpected request ${path}`)
  })
  const selectDate = date => {
    wrapper.getComponent(NDatePicker).vm.$emit('update:formatted-value', date)
    return wrapper.vm.$nextTick()
  }
  const form = wrapper.get('form.workshop-filters')
  await selectDate(savedDate)
  await form.trigger('submit')
  await flushPromises()
  expect(wrapper.get('tbody').text()).toContain('已保存的历史任务')
  const alert = wrapper.get('[role="alert"]')
  expect(alert.text()).toContain('已显示保存的日报。刷新失败：生产源暂不可用')
  await alert.findAll('button').find(button => button.text() === '重新查询').trigger('click')
  await flushPromises()
  expect(calls.at(-1).body).toEqual({ report_date: savedDate })

  await selectDate(newDate)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  await form.trigger('submit')
  await flushPromises()
  expect(calls.filter(call => call.path === '/api/v1/workshop/reports').at(-1).body).toEqual({ report_date: newDate })
  expect(wrapper.get('tbody').text()).toContain('新日期任务')
  expect(wrapper.text()).not.toContain('已保存的历史任务')
})

test('worker ignores a refresh failure that arrives after switching the production date', async () => {
  const oldDate = '2026-09-27'
  let finishRefresh
  const { wrapper } = await open('worker', ({ path, query, body }) => {
    if (path === '/api/v1/workshop/latest-date') return response({ report_date: stamp })
    if (path === '/api/v1/workshop/reports') {
      if (body.report_date === oldDate) return new Promise(resolve => { finishRefresh = resolve })
      return response(report)
    }
    if (path === '/api/v1/workshop/tasks') return response(taskResult(query.get('report_date') === oldDate ? '旧日期任务' : '最近切割任务'))
    throw new Error(`Unexpected request ${path}`)
  })
  const picker = wrapper.getComponent(NDatePicker)
  picker.vm.$emit('update:formatted-value', oldDate)
  await wrapper.vm.$nextTick()
  const form = wrapper.get('form.workshop-filters')
  await form.trigger('submit')
  await flushPromises()
  expect(form.get('button[type="submit"]').element.disabled).toBe(true)

  picker.vm.$emit('update:formatted-value', '2026-09-26')
  await wrapper.vm.$nextTick()
  finishRefresh(Response.json({ detail: '旧日期刷新失败' }, { status: 503 }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧日期任务')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(form.get('button[type="submit"]').element.disabled).toBe(false)
})

async function openPersonal(fetchResult) {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{ id: 'Cutter01' }] })
  const calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel')) return response({})
    const period = { start_date: url.searchParams.get('start_date'), end_date: url.searchParams.get('end_date') }
    calls.push(period)
    const result = response({ ...period, total: 0, page: 1, page_size: 10, items: [] })
    return fetchResult ? fetchResult(result, options.signal) : result
  })
  const wrapper = mount(MyConfirmedTasksPanel, { attachTo: document.body,
    global: { components: { AppDatePicker }, stubs: { teleport: true } } })
  await flushPromises()
  return { wrapper, calls, trigger: wrapper.get('button[aria-haspopup="dialog"]') }
}

test('personal background refresh leaves the date draft open and can be superseded by an applied period', async () => {
  let background
  const { wrapper, calls, trigger } = await openPersonal((result, signal) => {
    if (background) return new Promise(resolve => { Object.assign(background, { resolve: () => resolve(result), signal }) })
    return result
  })
  await trigger.trigger('click')
  const picker = wrapper.findAllComponents(NDatePicker)[0]
  picker.vm.$emit('update:formatted-value', '2026-09-27')
  const pending = {}
  background = pending
  const refresh = wrapper.vm.refresh()
  background = null
  await flushPromises()
  expect(trigger.attributes('aria-expanded')).toBe('true')
  expect(picker.props('formattedValue')).toBe('2026-09-27')
  const dialog = wrapper.get('[role="dialog"][aria-label="选择报表统计区间"]')
  await dialog.findAll('button').find(button => button.text() === '应用').trigger('click')
  await flushPromises()
  expect(pending.signal.aborted).toBe(true)
  expect(calls.at(-1)).toEqual({ start_date: '2026-09-27', end_date: stamp })
  pending.resolve()
  await refresh
  expect(trigger.text()).toContain('2026年09月27日')
  expect(wrapper.text()).toContain('所选日期暂无已确认任务')
})

test('personal recent days and current month use today after a historical query', async () => {
  const { wrapper, calls, trigger } = await openPersonal()
  const click = label => wrapper.get('[role="dialog"]').findAll('button').find(button => button.text() === label).trigger('click')
  await trigger.trigger('click')
  for (const picker of wrapper.findAllComponents(NDatePicker)) picker.vm.$emit('update:formatted-value', '2026-08-27')
  await click('应用')
  await flushPromises()
  expect(calls.at(-1)).toEqual({ start_date: '2026-08-27', end_date: '2026-08-27' })

  await trigger.trigger('click')
  await click('最近 7 天')
  await click('应用')
  await flushPromises()
  expect(calls.at(-1)).toEqual({ start_date: '2026-09-24', end_date: stamp })

  await trigger.trigger('click')
  await click('本月')
  await click('应用')
  await flushPromises()
  expect(calls.at(-1)).toEqual({ start_date: '2026-09-01', end_date: stamp })
})

test('manager source refresh and retry use the applied filters and retain rows while pending or failed', async () => {
  let finish
  let first = true
  const { wrapper, calls } = await open('manager', ({ path }) => {
    expect(path).toBe('/api/v1/workshop/range')
    if (first) { first = false; return response(taskResult('首次结果', 2)) }
    return new Promise(resolve => { finish = resolve })
  })
  const project = wrapper.findAllComponents(AppSelect).find(component => component.element.closest('label')?.textContent.startsWith('工程号'))
  project.vm.$emit('update:modelValue', '未查询工程')
  await flushPromises()
  wrapper.getComponent(AnalysisPanel).vm.$emit('refresh-report')
  await flushPromises()
  expect(wrapper.text()).toContain('首次结果')
  expect(calls.at(-1).query.get('refresh')).toBe('true')
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({
    task_id: 'task-8', project_name: '已查询工程', confirmation_status: 'confirmed', page: '2',
  })
  finish(response(taskResult('刷新结果', 2)))
  await flushPromises()
  expect(wrapper.text()).toContain('刷新结果')
  expect(project.props('modelValue')).toBe('未查询工程')

  wrapper.getComponent(AnalysisPanel).vm.$emit('refresh-report')
  await flushPromises()
  finish(Response.json({ detail: '后台更新失败' }, { status: 500 }))
  await flushPromises()
  expect(wrapper.text()).toContain('后台更新失败')
  expect(wrapper.text()).toContain('刷新结果')
  await wrapper.findAll('button').find(button => button.text() === '重新查询').trigger('click')
  await flushPromises()
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({
    task_id: 'task-8', project_name: '已查询工程', confirmation_status: 'confirmed', page: '2',
  })
  finish(response(taskResult('重试结果', 2)))
  await flushPromises()
  expect(wrapper.text()).toContain('重试结果')
})

test('manager updates the applied page from the report header', async () => {
  const { wrapper, calls } = await open('manager', () => response({
    ...taskResult('已应用结果', 2), meta: { report_data: { stale: true } },
  }))
  expect(wrapper.findAll('button').some(button => button.text() === '刷新')).toBe(false)
  await wrapper.get('form[aria-label="车间报表查询条件"]').trigger('submit')
  await flushPromises()
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({
    refresh: 'true', task_id: 'task-8', project_name: '已查询工程', confirmation_status: 'confirmed', page: '2',
  })
})

test('clearing task location drops only the linked task and keeps unsubmitted filters', async () => {
  const { wrapper, calls, router } = await open('manager', ({ query }) =>
    response(taskResult(query.has('task_id') ? '定位结果' : '区间结果', query.has('task_id') ? 2 : 1)))
  const project = wrapper.findAllComponents(AppSelect).find(component => component.element.closest('label')?.textContent.startsWith('工程号'))
  project.vm.$emit('update:modelValue', '未查询工程')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '清除任务定位').trigger('click')
  await flushPromises()
  expect(calls.at(-1).query.has('task_id')).toBe(false)
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({
    project_name: '已查询工程', confirmation_status: 'confirmed', page: '1',
  })
  expect(router.currentRoute.value.query.task).toBeUndefined()
  expect(router.currentRoute.value.query.task_line).toBeUndefined()
  expect(project.props('modelValue')).toBe('未查询工程')
  expect(wrapper.text()).toContain('区间结果')
  expect(wrapper.text()).not.toContain('清除任务定位')
})

test('manager snapshot polling cancels outstanding reads on navigation', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  let finish
  let first = true
  const { wrapper, calls, router } = await open('manager', () => {
    if (first) {
      first = false
      return response({ ...taskResult('旧统计', 2), meta: { report_data: { refreshing: true } } })
    }
    return new Promise(resolve => { finish = resolve })
  })
  expect(wrapper.text()).toContain('旧统计')
  await vi.advanceTimersByTimeAsync(5000)
  expect(calls).toHaveLength(2)
  await router.push('/other')
  expect(calls[1].signal.aborted).toBe(true)
  finish(response(taskResult('迟到统计', 2)))
  await vi.advanceTimersByTimeAsync(5000)
  expect(calls).toHaveLength(2)
  expect(wrapper.text()).toContain('其他页面')
  expect(wrapper.text()).not.toContain('迟到统计')
})

test('manager pagination, export and analysis keep the last successful date scope through draft edits and failure', async () => {
  let finish
  let first = true
  const { wrapper, calls } = await open('manager', () => {
    if (first) { first = false; return response(taskResult('保留的记录', 2)) }
    return new Promise(resolve => { finish = resolve })
  })
  const controls = wrapper.getComponent(StandardReportQuery)
  controls.vm.$emit('update:startDate', '2026-09-22')
  controls.vm.$emit('update:endDate', '2026-09-25')
  await flushPromises()
  expect(controls.props('dateDirty')).toBe(true)
  expect(controls.text()).not.toMatch(/图表类型|导出报表/)
  const exportDialog = await openExport(wrapper)
  await exportDialog.findAll('button').find(button => button.text() === '下载 PDF').trigger('click')
  const exportRequest = wrapper.getComponent(WorkshopView).emitted('export')[0]
  expect(exportRequest).toEqual([expect.objectContaining({
    period_start: stamp, period_end: stamp, parameters: expect.objectContaining({ task_id: 'task-8' }),
  }), 'pdf'])
  controls.vm.$emit('submit')
  await flushPromises()
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({ start_date: '2026-09-22', end_date: '2026-09-25' })
  finish(Response.json({ detail: '数据源暂不可用' }, { status: 500 }))
  await flushPromises()
  expect(wrapper.text()).toContain('数据源暂不可用')
  expect(wrapper.text()).toContain('保留的记录')

  await wrapper.get('button[aria-label="第 1 页"]').trigger('click')
  await flushPromises()
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({ start_date: stamp, end_date: stamp, page: '1', task_id: 'task-8' })
  finish(response(taskResult('上一页的记录', 1)))
  await flushPromises()
  expect(wrapper.text()).toContain('上一页的记录')
  wrapper.getComponent(AnalysisPanel).vm.$emit('refresh-report')
  await flushPromises()
  expect(Object.fromEntries(calls.at(-1).query)).toMatchObject({ start_date: stamp, end_date: stamp, task_id: 'task-8', refresh: 'true' })
  finish(response(taskResult('重新读取的记录', 1)))
  await flushPromises()
  expect(wrapper.text()).toContain('重新读取的记录')
})

test('manager returns to earlier filters using the browser cache', async () => {
  const { wrapper, calls } = await open('manager', ({ query }) =>
    response(taskResult(`记录 ${query.get('start_date')}`, Number(query.get('page')))))
  const controls = wrapper.getComponent(StandardReportQuery)
  async function applyDates(start, end) {
    controls.vm.$emit('update:startDate', start)
    controls.vm.$emit('update:endDate', end)
    await flushPromises()
    controls.vm.$emit('submit')
    await flushPromises()
  }
  await applyDates('2026-09-01', '2026-09-05')
  expect(calls.at(-1).query.has('refresh')).toBe(false)
  await applyDates('2026-09-05', '2026-09-10')
  expect(calls.at(-1).query.has('refresh')).toBe(false)
  expect(calls).toHaveLength(3)
  await applyDates('2026-09-01', '2026-09-05')
  expect(calls).toHaveLength(3)
  expect(wrapper.text()).toContain('记录 2026-09-01')
})

test('a chart choice preserves a failed task link and exports the previous successful scope', async () => {
  let first = true
  const pending = []
  const { wrapper, router } = await open('manager', call => {
    if (first) { first = false; return response(taskResult('当前范围', 2)) }
    return new Promise(resolve => pending.push({ ...call, resolve }))
  })
  const next = { ...linked, start: '2026-08-30', end: '2026-08-31', project: '其他工程', task: 'T-8', page: '1' }
  await router.push({ query: next })
  await flushPromises()
  pending[0].resolve(Response.json({ detail: '数据源暂不可用' }, { status: 500 }))
  await flushPromises()
  const exportDialog = await openExport(wrapper)
  exportDialog.getComponent(AppSelect).vm.$emit('update:modelValue', 'line')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ ...next, chart: 'line' })
  expect(pending).toHaveLength(1)
  await exportDialog.findAll('button').find(button => button.text() === '导出 HTML').trigger('click')
  const exportRequest = wrapper.getComponent(WorkshopView).emitted('export')[0]
  expect(exportRequest).toEqual([expect.objectContaining({
    period_start: stamp, period_end: stamp, project_code: '已查询工程',
    parameters: expect.objectContaining({ task_id: 'task-8', chart_type: 'line' }),
  }), 'html'])
  await router.push({ query: { ...next, project: '新项目' } })
  await flushPromises()
  await router.push({ query: linked })
  await flushPromises()
  expect(pending[1].signal.aborted).toBe(true)
  pending[1].resolve(response(taskResult('其他项目迟到的记录', 1)))
  await flushPromises()
  expect(wrapper.text()).not.toContain('其他项目迟到的记录')
  expect(wrapper.text()).toContain('当前范围')
})

test('the default manager report follows the current day and clears old tasks immediately after midnight', async () => {
  let first = true
  let finish
  const { wrapper, calls, router } = await open('manager', call => {
    expect(call.path).toBe('/api/v1/workshop/range')
    if (first) { first = false; return response(taskResult('昨天的任务')) }
    return new Promise(resolve => { finish = resolve })
  }, {})
  expect(calls.map(call => call.query.get('start_date'))).toEqual([stamp])
  expect(wrapper.text()).toContain('昨天的任务')
  await router.push('/other')
  calendar.today = '2026-10-01'
  await router.push('/workshop')
  await flushPromises()
  expect(wrapper.text()).not.toContain('昨天的任务')
  expect(calls.at(-1).query.get('start_date')).toBe('2026-10-01')
  finish(response({ ...taskResult(''), items: [], total: 0,
    report: { ...report, period_start: '2026-10-01', period_end: '2026-10-01', item_count: 0 } }))
  await flushPromises()
  expect(wrapper.text()).toContain('当前条件下暂无任务')
})

test('the manager sees confirmed worker totals and task counts from the same period', async () => {
  const { wrapper } = await open('manager', () => response({
    ...taskResult('取样任务', 2),
    report: { ...report, item_count: 10, confirmed_count: 3, project_count: 2 },
    worker_summaries: [{ worker_id: 'w1', worker_name: '张三', company_no: '10032', confirmed_task_count: 3,
      total_cut_length: 87.53, total_work_time_seconds: 3900, work_time_share: 42.64, last_confirmed_at: '2026-09-30T18:20:00+08:00' }],
  }))
  const overview = wrapper.get('[aria-label="车间任务概况"]')
  expect(overview.text()).toMatch(/全部任务10\s*项.*待确认7\s*项.*已确认3\s*项.*确认率30.0\s*%/)
  const summary = wrapper.findAll('section').find(section => section.find('h2').exists() && section.get('h2').text() === '工人工时汇总')
  expect(summary.text()).toContain('按当前确认人统计，只包含已确认任务')
  expect(summary.findAll('tbody td').slice(1, 7).map(cell => cell.text())).toEqual(['10032', '张三', '3 项', '87.5 米', '01:05:00', '42.6%'])
})
