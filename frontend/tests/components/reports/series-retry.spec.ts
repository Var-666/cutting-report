// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { queryClient } from '@/api/queryClient'
import ProfileCuttingMonthly from '@/components/profile-cutting/ProfileCuttingMonthly.vue'
import WeldingMonthlyTable from '@/components/welding/WeldingMonthlyTable.vue'
import WeldingProductionCharts from '@/components/welding/WeldingProductionCharts.vue'
import { resetAppState, setAdminSession } from '../../fixtures/appState'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  queryClient.clear()
  resetAppState()
})

test('重试只刷新失败的报表，保留原产线、设备和查询条件', async () => {
  setAdminSession()
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
    Response.json({ detail: '采集失败' }, { status: 503 }))
  const global = { plugins: [createPinia()] }
  const today = '2026-08-18'
  const welding = { active: true, lineId: 'welding-1', projectNo: 'P01', deviceNo: 'D01', refresh: 0 }
  const views = [
    mount(ProfileCuttingMonthly, { global, props: { active: true, lineId: 'profile-1', today, revision: 0 } }),
    mount(WeldingMonthlyTable, { global, props: welding }),
    mount(WeldingProductionCharts, { global, props: { ...welding, report: null, today, appliedLabel: '当日' } }),
  ]
  await flushPromises()
  const requests = () => fetch.mock.calls.map(([url, init]) => ({
    url: String(url), line: new Headers(init?.headers).get('X-Production-Line'),
  }))
  const initial = requests()
  expect(initial.map(({ url }) => url.split('?')[0])).toEqual([
    '/api/v1/profile-cutting/monthly', '/api/v1/welding/statistics/monthly', '/api/v1/welding/dashboard',
  ])
  expect(initial.map(({ line }) => line)).toEqual(['profile-1', 'welding-1', 'welding-1'])
  fetch.mockClear()
  for (const [index, view] of views.entries()) {
    expect(view.get('[role="alert"]').text()).toContain('采集失败')
    const retry = view.get('button')
    expect(retry.text()).toBe('重试')
    await retry.trigger('click')
    await flushPromises()
    const { url, line } = initial[index]
    expect(requests()).toEqual([{ url: url + (url.includes('?') ? '&' : '?') + 'refresh=true', line }])
    fetch.mockClear()
  }
})

test('型材月表区分零值和缺测，汇总采用接口返回的区间统计', async () => {
  setAdminSession()
  const activity = { completed_parts: 0, part_length_m: null, utilization: null, coverage: 0 }
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ success: true, data: {
    start: '2026-07-01', end: '2026-08-18',
    rows: [
      { period: '2026-08-01', cut_length_m: 0, activity },
      { period: '2026-07-01', cut_length_m: 12.5, activity: { ...activity, coverage: 100 } },
    ],
    summary: { cut_length_m: 12.5, activity: { ...activity, coverage: 61.2 } },
  } }))
  const view = mount(ProfileCuttingMonthly, {
    global: { plugins: [createPinia()] },
    props: { active: true, lineId: 'profile-1', today: '2026-08-18', revision: 0 },
  })
  await flushPromises()
  expect(view.get('thead').text()).toContain('整料切割 (m)')
  const values = (selector: string) => view.get(selector).findAll('td').map(td => td.text())
  expect(values('tbody tr').slice(2)).toEqual(['0', '—', '0.0', '—', '—', '0.0%'])
  expect(values('tfoot').slice(4)).toEqual(['12.5', '—', '—', '61.2%'])

  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ detail: '月度采集超时' }, { status: 503 }))
  await view.setProps({ revision: 1 })
  await flushPromises()
  expect(view.get('[role="alert"]').text()).toContain('月度采集超时')
  expect(values('tbody tr').slice(2)).toEqual(['0', '—', '0.0', '—', '—', '0.0%'])
  expect(values('tfoot').slice(4)).toEqual(['12.5', '—', '—', '61.2%'])
})

test('焊接月表一次展示全年，嵌入页收到月份数，汇总取自区间统计', async () => {
  setAdminSession()
  const rows = Array.from({ length: 12 }, (_, index) => ({
    production_month: `2026-${String(12 - index).padStart(2, '0')}`,
    weld_length_m: 2.5, welding_time: 1, involved_part_count: 1, job_count: 2,
  }))
  const totals = { weld_length_m: 30, working_hours: 12, involved_part_count: 12, job_count: 24 }
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ success: true, data: { rows, totals } }))
  const view = mount(WeldingMonthlyTable, {
    global: { plugins: [createPinia()] },
    props: { active: true, embedded: true, lineId: 'welding-1', projectNo: 'P01', deviceNo: 'D01', refresh: 0 },
  })
  await flushPromises()
  const months = view.findAll('tbody tr')
  expect(months).toHaveLength(12)
  expect(months[11].get('td').text()).toBe('12')
  expect(view.emitted('update:count')?.at(-1)).toEqual([12])
  expect(view.get('tfoot').findAll('td').map(td => td.text())).toEqual(['汇总', '12 个月', '30.0', '12.0', '12', '24'])
})
