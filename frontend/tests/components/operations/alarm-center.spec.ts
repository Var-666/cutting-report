// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { toast } from 'vue-sonner'
import AlarmCenterView from '@/views/AlarmCenterView.vue'
import { resetAppState } from '../../fixtures/appState'
import { deferred } from '../../fixtures/requests'

enableAutoUnmount(afterEach)
afterEach(() => {
  resetAppState()
  vi.restoreAllMocks()
})

test('第二页切到当前异常时回到第一页，等待结果期间清除旧告警', async () => {
  const pending = deferred<Response>()
  const queries: URLSearchParams[] = []
  const result = (page: number, open: boolean) => Response.json({ success: true, data: {
    monitors: [],
    incidents: {
      items: [{ incident_id: 'a', machine_no: 'Cutter01', severity: 'high', alarm_code: 'W-104',
        first_start_time: '2026-12-22T09:42:00', closed_duration_seconds: open ? null : 1320,
        alarm_desc: open ? '水压过低' : '气压已恢复', status: open ? 'open' : 'closed' }],
      page, page_count: open ? 1 : 2, total: open ? 1 : 11, all_total: 11, open_count: 1,
      severity_counts: { high: 11 },
    },
    reports: { items: [], page: 1, total: 0, page_count: 1, completed_count: 0 },
  } })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    if (url.pathname !== '/api/v1/alarm-center') throw new Error(url.pathname)
    queries.push(url.searchParams)
    return url.searchParams.has('status') ? pending.promise : result(Number(url.searchParams.get('incident_page')), false)
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  await view.get('.alarm-list button[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(queries.at(-1)?.get('incident_page')).toBe('2')
  expect(view.get('.alarm-name').text()).toBe('气压已恢复')
  const closed = view.get('.alarm-list [role="row"]')
  for (const value of ['W-104', '20KW切割机', '12-22 09:42', '已恢复', '22 分钟']) {
    expect(closed.text()).toContain(value)
  }
  await view.get('.alarm-status-filter').trigger('click')
  await flushPromises()
  expect(view.find('.alarm-name').exists()).toBe(false)
  expect(Object.fromEntries(queries.at(-1)!)).toMatchObject({ incident_page: '1', status: 'open' })
  pending.resolve(result(1, true))
  await flushPromises()
  expect(view.get('.alarm-name').text()).toBe('水压过低')
  const open = view.get('.alarm-list [role="row"]')
  expect(open.text()).toContain('一般')
  expect(open.text()).not.toContain('已恢复')
})

test('未启用的监控只弹出短时通知，刷新相同设备不重复提醒', async () => {
  const warning = vi.spyOn(toast, 'warning')
  let enabled = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    if (url.pathname !== '/api/v1/alarm-center') throw new Error(url.pathname)
    return Response.json({ success: true, data: {
      monitors: [{ device_id: 'Cutter01', name: '20KW切割机', status: { enabled, worker_running: enabled, last_alarm_id: 0 } }],
      incidents: { items: [], page: 1, page_count: 1, total: 0, all_total: 0, open_count: 0, severity_counts: {} },
      reports: { items: [], page: 1, page_count: 1, total: 0, completed_count: 0 },
    } })
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  expect(warning).toHaveBeenCalledWith(expect.stringContaining('20KW切割机 监控未启用'), { duration: 4000 })
  const refresh = view.get('button[aria-label="刷新数据"]')
  await refresh.trigger('click')
  await flushPromises()
  expect(warning).toHaveBeenCalledTimes(1)
  enabled = true
  await refresh.trigger('click')
  await flushPromises()
  expect(view.get('[aria-label="设备监控状态"]').text()).not.toContain('未启用')
  enabled = false
  await refresh.trigger('click')
  await flushPromises()
  expect(warning).toHaveBeenCalledTimes(2)
})
