// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { reportCache } from '@/api/reportCache'
import { setDeviceCatalog } from '@/state/deviceContext'
import LeadershipReportView from '@/views/LeadershipReportView.vue'
import EnergyPeriodReportView from '@/views/EnergyPeriodReportView.vue'
import ProfileCuttingReportView from '@/views/ProfileCuttingReportView.vue'
import { resetAppState } from '../../fixtures/appState'

vi.mock('echarts/core', async importOriginal => ({
  ...await importOriginal<typeof import('echarts/core')>(),
  init: (element: HTMLElement) => ({ getDom: () => element, setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() }),
}))

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  reportCache.clear()
  resetAppState()
})

test('同一套料的多个任务名逐行展示，跨页延续序号且汇总保持一份', async () => {
  setDeviceCatalog({ default_device_id: 'Profile01', items: [{
    id: 'Profile01', type: 'profile_cutting', name: '型材一线', type_name: '型材切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/profile-cutting/reports',
  }] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { matches: false, media }))
  const day = '2026-12-24'
  const tasks = Array.from({ length: 11 }, (_, i) => ({
    lot_no: 'X', task_names: ['梁-' + (i + 1)], period_parts: 3, completed_parts: 3, part_count: 5,
    completion_percent: 60, cut_length_m: 2.4, started_at: null, completed_at: day + 'T09:00:00',
  }))
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const params = new URL(String(input), 'http://localhost').searchParams
    const page = Number(params.get('page'))
    const size = Number(params.get('page_size'))
    return Response.json({ success: true, data: {
      start: day, end: day, total: 1, task_total: tasks.length, page, page_size: size, analysis_enabled: false,
      tasks: tasks.slice((page - 1) * size, page * size), active_count: 0, trend: [], timeline: [],
      granularity: 'hour', meta: { report_data: { data_as_of: new Date().toISOString() } },
      summary: { lot_count: 1, cut_length_m: 2.4, activity: { utilization: null, coverage: null, completed_parts: 3 } },
    } })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'profile-cutting-report', component: ProfileCuttingReportView },
    { path: '/model-usage', name: 'model-usage', component: {} },
  ] })
  await router.push('/?start=' + day + '&end=' + day)
  const view = mount(ProfileCuttingReportView, { global: { plugins: [createPinia(), router] } })
  await flushPromises()
  const rows = () => view.findAll('[aria-label="套料生产明细表"] tbody tr').map(row => row.findAll('td').map(cell => cell.text()))
  expect(view.findAll('[aria-label="套料生产明细表"] th').map(cell => cell.text())).toEqual([
    '序号', '船号', '船名', '分段号', '套料号', '任务名', '整料切割 (m)', '开始时间', '结束时间',
  ])
  expect(rows().map(row => row[5])).toEqual(tasks.slice(0, 10).map(task => task.task_names[0]))
  await view.get('[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(rows()).toEqual([['11', '—', '—', '—', 'X', '梁-11', '2.4', '—', day + ' 09:00']])
  expect(view.findAll('.pc-kpi-val strong')[1].text()).toBe('1')
  expect(view.findAll('.pc-kpi-foot')[1].text()).toContain('完工零件 3 件')
})

test.each([
  ['leadership-report', LeadershipReportView, '每日生产明细', '6', '511'],
  ['equipment-report', EnergyPeriodReportView, '任务能耗明细表', '11', '2026-06-01'],
] as const)('%s 在同样页数的新区间显示第一条记录', async (name, component, label, second, value) => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { matches: false, media }))
  const ok = (data: unknown) => Response.json({ success: true, data })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    const day = url.searchParams.get('start_date') ?? '2026-04-01'
    if (url.pathname === '/api/v1/leadership-report') {
      const rows = Array.from({ length: 12 }, (_, i) => ({
        period_start: day.slice(0, 8) + String(i + 1).padStart(2, '0'),
        task_count: (day.startsWith('2026-06') ? 500 : 100) + i, cut_length_m: 25, groove_length_m: 0,
        work_time_seconds: 300, missing_groove_length_count: 0, missing_cut_length_count: 0,
      }))
      return ok({ daily_records: rows, monthly_records: [rows[0]], current_month_total: rows[0],
        twelve_month_total: rows[0], comparison_metrics: {}, snapshot: { data_as_of: new Date().toISOString() } })
    }
    if (url.pathname === '/api/v1/energy-report/range') {
      return ok({ task_report: {
        report_date: day, period_start: day, period_end: url.searchParams.get('end_date'), equipment_scope: ['Cutter01'],
        energy_connected: true, energy_coverage_percent: 100, units: { electricity: 'kWh', gas: 'Nm³' },
        records: Array.from({ length: 21 }, (_, i) => ({ task_id: 'A' + i, project_code: day,
          work_time: 3600, electricity_consumption: 10, gas_consumption: 0 })),
        summary: { task_count: 21, total_work_time: 75600, total_electricity_consumption: 210, total_gas_consumption: 0,
          electricity_record_count: 21, gas_record_count: 21, electricity_per_work_hour: 10, gas_per_work_hour: 0 },
      } })
    }
    return ok({ rows: [], syncing: false })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', name, component }] })
  await router.push('/?start=2026-05-01&end=2026-05-12')
  const view = mount(component, { global: { plugins: [createPinia(), router] } })
  await flushPromises()
  const first = () => view.get('[aria-label="' + label + '"] tbody tr')
  await view.get('[aria-label="第 2 页"]').trigger('click')
  expect(first().get('td').text()).toBe(second)
  await router.push('/?start=2026-06-01&end=2026-06-12')
  await flushPromises()
  expect(first().get('td').text()).toBe('1')
  expect(first().text()).toContain(value)
})
