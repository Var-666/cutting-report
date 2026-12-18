// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDatePicker } from 'naive-ui'
import { afterEach, expect, test, vi } from 'vitest'
import { setDeviceCatalog } from '@/api/deviceContext'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import MyConfirmedTasksPanel from '@/components/workshop/MyConfirmedTasksPanel.vue'
import { stamp, response, report, taskResult, open, getButton } from './workshop-refresh-fixtures'
import { cuttingLine, deferred } from '../../fixtures/type-fixtures'

enableAutoUnmount(afterEach)

test('worker waits for the latest date snapshot before loading or synchronizing a report', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const day = '2026-09-28'
  let reads = 0
  const { calls } = await open('worker', ({ path }) => {
    if (path.endsWith('/latest-date')) return ++reads === 1
      ? Response.json({ detail: '准备中' }, { status: 503, headers: { 'X-Report-Error': 'snapshot_refresh_busy' } })
      : response({ report_date: day })
    if (path.endsWith('/reports')) return response({ ...report, report_date: day })
    if (path.endsWith('/tasks')) return response(taskResult('P1'))
    throw new Error(path)
  })
  expect(calls).toHaveLength(1)
  await vi.advanceTimersByTimeAsync(5000)
  await flushPromises()
  expect(reads).toBe(2)
  expect(calls[2].query.get('report_date')).toBe(day)
  expect(calls[3].body).toEqual({ report_date: day })
})

test('a failed date lookup can retry without synchronizing an assumed date', async () => {
  const { wrapper, calls } = await open('worker', ({ path, query }) => {
    if (path.endsWith('/latest-date')) return query.get('refresh') === 'true'
      ? response({ report_date: stamp })
      : Response.json({ detail: '暂不可用' }, { status: 503, headers: { 'X-Report-Error': 'source_unavailable' } })
    if (path.endsWith('/reports')) return response(report)
    if (path.endsWith('/tasks')) return response(taskResult('P1'))
    throw new Error(path)
  })
  expect(calls).toHaveLength(1)
  await getButton(wrapper, '重新查询').trigger('click')
  await flushPromises()
  expect(calls[1].query.get('refresh')).toBe('true')
  expect(calls[3].body).toEqual({ report_date: stamp })
})

test('a linked worker date is independent of the latest date snapshot', async () => {
  const day = '2026-09-18'
  const { calls } = await open('worker', ({ path }) => {
    if (path.endsWith('/reports')) return response({ ...report, report_date: day })
    if (path.endsWith('/tasks')) return response(taskResult('P1'))
    throw new Error(path)
  }, { start: day, end: day })
  expect(calls[0].path).toBe('/api/v1/workshop/tasks')
  expect(calls[0].query.get('report_date')).toBe(day)
  expect(calls[1].body).toEqual({ report_date: day })
})

test('worker synchronizes the selected production day once and automatic polling only reads tasks', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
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
  expect(form.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(false)
  await form.trigger('submit')
  await flushPromises()

  expect(calls.filter(call => call.path === '/api/v1/workshop/reports').at(-1)?.body).toEqual({ report_date: previousDate })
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
  const selectDate = (date: string) => {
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
  await getButton(alert, '重新查询').trigger('click')
  await flushPromises()
  expect(calls.at(-1)?.body).toEqual({ report_date: savedDate })

  await selectDate(newDate)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  await form.trigger('submit')
  await flushPromises()
  expect(calls.filter(call => call.path === '/api/v1/workshop/reports').at(-1)?.body).toEqual({ report_date: newDate })
  expect(wrapper.get('tbody').text()).toContain('新日期任务')
  expect(wrapper.text()).not.toContain('已保存的历史任务')
})

test('worker ignores a refresh failure that arrives after switching the production date', async () => {
  const oldDate = '2026-09-27'
  const pending = deferred<Response>()
  const { wrapper } = await open('worker', ({ path, query, body }) => {
    if (path === '/api/v1/workshop/latest-date') return response({ report_date: stamp })
    if (path === '/api/v1/workshop/reports') {
      if (body.report_date === oldDate) return pending.promise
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
  expect(form.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)

  picker.vm.$emit('update:formatted-value', '2026-09-26')
  await wrapper.vm.$nextTick()
  pending.resolve(Response.json({ detail: '旧日期刷新失败' }, { status: 503 }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧日期任务')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(form.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(false)
})

async function openPersonal(fetchResult?: (response: Response, signal?: AbortSignal | null) => Response | Promise<Response>) {
  vi.setSystemTime(new Date(`${stamp}T01:00:00Z`))
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  const calls: { start_date: string | null; end_date: string | null }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel')) return response({})
    const period = { start_date: url.searchParams.get('start_date'), end_date: url.searchParams.get('end_date') }
    calls.push(period)
    const result = response({ ...period, total: 0, page: 1, page_size: 10, items: [] })
    return fetchResult ? fetchResult(result, options?.signal) : result
  })
  const wrapper = mount(MyConfirmedTasksPanel, { attachTo: document.body,
    global: { components: { AppDatePicker }, stubs: { teleport: true } } })
  await flushPromises()
  return { wrapper, calls, trigger: wrapper.get('button[aria-haspopup="dialog"]') }
}

test('personal background refresh leaves the date draft open and can be superseded by an applied period', async () => {
  let background = false
  let previousSignal: AbortSignal | null | undefined
  let backgroundResult: Response | undefined
  const pending = deferred<Response>()
  const { wrapper, calls, trigger } = await openPersonal((result, signal) => {
    if (!background) return result
    backgroundResult = result
    previousSignal = signal
    return pending.promise
  })
  await trigger.trigger('click')
  const picker = wrapper.findAllComponents(NDatePicker)[0]
  picker.vm.$emit('update:formatted-value', '2026-09-27')
  background = true
  const refresh = wrapper.vm.refresh()
  background = false
  await flushPromises()
  expect(trigger.attributes('aria-expanded')).toBe('true')
  expect(picker.props('formattedValue')).toBe('2026-09-27')
  const dialog = wrapper.get('[role="dialog"][aria-label="选择报表统计区间"]')
  await getButton(dialog, '应用').trigger('click')
  await flushPromises()
  expect(previousSignal?.aborted).toBe(true)
  expect(calls.at(-1)).toEqual({ start_date: '2026-09-27', end_date: stamp })
  expect(backgroundResult).toBeDefined()
  pending.resolve(backgroundResult ?? response(null))
  await refresh
  expect(trigger.text()).toContain('2026年09月27日')
  expect(wrapper.text()).toContain('所选日期暂无已确认任务')
})

test('personal recent days and current month use today after a historical query', async () => {
  const { wrapper, calls, trigger } = await openPersonal()
  const click = (label: string) => getButton(wrapper.get('[role="dialog"]'), label).trigger('click')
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
