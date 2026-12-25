// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { Toaster, toast } from 'vue-sonner'
import { reportCache } from '@/api/reportCache'
import { setDeviceCatalog } from '@/state/deviceContext'
import LeadershipReportView from '@/views/LeadershipReportView.vue'
import { resetAppState } from '../../fixtures/appState'

vi.mock('echarts/core', async importOriginal => ({
  ...await importOriginal<typeof import('echarts/core')>(),
  init: (element: HTMLElement) => ({ getDom: () => element, setOption() {}, resize() {}, dispose() {} }),
}))

enableAutoUnmount(afterEach)
afterEach(() => {
  reportCache.clear()
  resetAppState()
})

test('领导报表仅弹出所选日期的缺测提示，实测零值和其他月份的缺测不触发提醒', async () => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { matches: false, media }))
  const warning = vi.spyOn(toast, 'warning')
  const refreshed: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname !== '/api/v1/leadership-report') throw new Error(url.pathname)
    const date = url.searchParams.get('start_date')
    if (date && url.searchParams.has('refresh')) refreshed.push(date)
    const missing = date === '2026-12-01' ? 0 : date ? 1 : 89
    const row = {
      period_start: date || url.searchParams.get('report_month') + '-01',
      task_count: missing + 1, cut_length_m: 25, groove_length_m: 0, work_time_seconds: 300,
      missing_groove_length_count: missing, missing_cut_length_count: 0,
    }
    return Response.json({ success: true, data: {
      daily_records: [row], monthly_records: [row], current_month_total: row, twelve_month_total: row,
      comparison_metrics: {}, snapshot: { data_as_of: new Date().toISOString() },
    } })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'leadership-report', component: LeadershipReportView },
  ] })
  await router.push('/?start=2026-12-01&end=2026-12-01')
  const view = mount({ render: () => h('div', [h(LeadershipReportView), h(Toaster)]) }, {
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  const daily = view.get('[role="group"][aria-label="每日生产明细"]')
  expect(daily.findAll('tbody td')[4].text()).toBe('0.0')
  expect(view.get('[role="group"][aria-label="近 12 个月生产统计明细"] tfoot td span > [title]').attributes('title')).toContain('89 项')
  expect(warning).not.toHaveBeenCalled()

  await router.push('/?start=2026-12-02&end=2026-12-02')
  await flushPromises()
  expect(warning).toHaveBeenCalledTimes(1)
  expect(warning).toHaveBeenCalledWith('当前区间坡口长度缺测 1 项', expect.objectContaining({ duration: 4000 }))
  expect(view.get('[data-sonner-toast]').text()).toContain('坡口长度缺测 1 项')
  expect(view.get('[data-close-button]').isVisible()).toBe(true)
  expect(view.getComponent(LeadershipReportView).text()).not.toContain('坡口长度缺测')
  expect(daily.get('tfoot td span > [title]').attributes('title')).toBe('坡口长度缺测 1 项')
  await view.get('[data-slot="lr-submit"]').trigger('click')
  await flushPromises()
  expect(refreshed).toEqual(['2026-12-02'])
  expect(warning).toHaveBeenCalledTimes(1)
})
