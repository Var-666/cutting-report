// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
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
      items: [{ incident_id: 'a', machine_no: 'Cutter01', severity: 'high',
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
  await view.get('.alarm-status-filter').trigger('click')
  await flushPromises()
  expect(view.find('.alarm-name').exists()).toBe(false)
  expect(Object.fromEntries(queries.at(-1)!)).toMatchObject({ incident_page: '1', status: 'open' })
  pending.resolve(result(1, true))
  await flushPromises()
  expect(view.get('.alarm-name').text()).toBe('水压过低')
})
