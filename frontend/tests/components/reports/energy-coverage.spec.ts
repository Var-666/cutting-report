// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { reportCache } from '@/api/reportCache'
import { setDeviceCatalog } from '@/state/deviceContext'
import EnergyPeriodReportView from '@/views/EnergyPeriodReportView.vue'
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

test('电气各缺一条时，读数覆盖率与双表齐全率分开，单位工时使用各通道的有效工时', async () => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  const ok = (data: unknown) => Response.json({ success: true, data })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/energy-report/tasks') {
      return ok({
        report_date: url.searchParams.get('report_date'), equipment_scope: ['Cutter01'],
        energy_connected: true, energy_coverage_percent: 50, units: { electricity: 'kWh', gas: 'Nm³' },
        records: [
          { task_id: 'A', work_time: 3600, electricity_consumption: 10, gas_consumption: null },
          { task_id: 'B', work_time: 3600, electricity_consumption: null, gas_consumption: 0 },
        ],
        summary: {
          task_count: 2, total_work_time: 7200, total_electricity_consumption: 10, total_gas_consumption: 0,
          electricity_record_count: 1, gas_record_count: 1, electricity_per_work_hour: 10, gas_per_work_hour: 0,
        },
      })
    }
    if (url.pathname === '/api/v1/energy-report/monthly-range') return ok({ rows: [], syncing: false })
    if (url.pathname === '/api/v1/energy-report/day') return ok({ rows: [] })
    throw new Error(url.pathname)
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', name: 'equipment-report', component: EnergyPeriodReportView }],
  })
  await router.push('/')
  const view = mount(EnergyPeriodReportView, { global: { plugins: [createPinia(), router] } })
  await flushPromises()
  const strip = view.get('[aria-label="设备区间汇总"]').text()
  expect(strip).toContain('50%')
  expect(strip).toContain('2 / 4 条读数')
  expect(view.get('[aria-label="双表齐全率 0.0%"]').text()).toContain('0.0%')
  expect(view.text()).toContain('10.0kWh/h')
  expect(view.text()).toContain('0.0Nm³/h')

  const reads = vi.mocked(fetch).mock.calls.length
  const filters = view.get('[aria-label="按匹配状态筛选"]').findAll('button')
  await filters.find(button => button.text().startsWith('齐全'))!.trigger('click')
  expect(view.get('[role="tabpanel"][data-state="active"] [role="status"]').text()).toContain('当前状态筛选下暂无任务')
  expect(view.get('[aria-label="设备区间汇总"]').text()).toBe(strip)
  await filters.find(button => button.text().startsWith('缺项'))!.trigger('click')
  await flushPromises()
  expect(view.findAll('[aria-label="任务能耗明细表"] tbody tr')).toHaveLength(2)
  expect(vi.mocked(fetch).mock.calls).toHaveLength(reads)
})
