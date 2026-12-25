// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { reportToday } from '@/api/reportDates'
import type { MarkingReport, MarkingTask } from '@/api/generated/types.gen'
import { queryClient } from '@/api/queryClient'
import { markingReport } from '@/components/marking/report'
import { analyzeMarking } from '@/components/marking/analysis'
import MarkingReportView from '@/views/MarkingReportView.vue'
import { setDeviceCatalog, deviceSelection } from '@/state/deviceContext'
import { useRouteStore } from '@/store/modules/route'
import { resetAppState, setAdminSession, setMemberSession } from '../../fixtures/appState'
import SidebarLinesSection from '@/layouts/modules/SidebarLinesSection.vue'
import { SidebarProvider } from '@/components/ui/sidebar'
import { h } from 'vue'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  resetAppState()
  queryClient.clear()
})

test('管理员无需设备目录配置即可找到拼板流水线，受限成员不能看到该入口', async () => {
  setAdminSession()
  setDeviceCatalog({ items: [], default_device_id: '' })
  const pinia = createPinia()
  const nav = useRouteStore(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', component: MarkingReportView },
    { path: '/admin/marking/reports', name: 'marking-report', component: MarkingReportView },
  ] })
  const wrapper = mount(SidebarProvider, {
    global: { plugins: [pinia, router] },
    slots: { default: () => h(SidebarLinesSection, { lines: [], activeKey: 'marking-report' }) },
  })
  const link = 'a[aria-label="拼板流水线"]'
  expect(wrapper.get(link).attributes('href')).toBe('/admin/marking/reports')
  expect(nav.searchMenus.filter(m => m.routePath === '/admin/marking/reports')).toHaveLength(1)
  expect(deviceSelection.id).toBe('')
  setMemberSession('profile-cutting-report')
  await wrapper.vm.$nextTick()
  expect(wrapper.find(link).exists()).toBe(false)
  expect(nav.searchMenus.some(m => m.routePath === '/admin/marking/reports')).toBe(false)
})

const today = reportToday()
const detailUrl = '/api/v1/marking/report?start=' + today + '&end=' + today
const task: MarkingTask = {
  ship: 'S01', section: 'A02', program: 'A02-ZP01', length: 10, travel: 1, seconds: 1800,
  started_at: today + 'T08:30:00', finished_at: today + 'T09:00:00',
}
const totals = {
  sheets: 2, length: 20, travel: 2, seconds: 3600, utilization: 112000 / 1610,
  equipment: { powered: 1610, running: 1120, idle: 120, error: 370, marking: 540 },
}
const empty = { sheets: null, length: null, travel: null, seconds: null, utilization: null, equipment: null }
const now = new Date().toISOString()
const source: MarkingReport = {
  ...totals, start: today, end: today, periods: [{ ...totals, period: today }],
  tasks: [task, { ...task, started_at: today + 'T09:10:00', finished_at: today + 'T09:40:00' }],
  meta: { report_data: {
    line_id: '@marking', report_type: 'marking:month', data_version: 'a', source: 'snapshot',
    data_as_of: now, refreshed_at: now, expires_at: new Date(Date.now() + 60000).toISOString(),
    stale: false, refreshing: false, refresh_failed: false,
  } },
}
const ok = (data: MarkingReport | null) => Response.json({ success: true, data })

test('同名程序分别计数，划线长度按完工小时计，跨小时加工时间按实际区间切分', () => {
  const report = markingReport(source)
  expect(report.hours.map(h => [h.tick, h.length, h.minutes])).toEqual([['08:00', 0, 30], ['09:00', 20, 30]])
  expect(analyzeMarking(report)?.trace).toMatchObject({ average: 20, perSheet: 10 })
  expect(analyzeMarking(markingReport({ ...source, ...empty, tasks: [] }))).toBeNull()
})

test('接口数据联动指标、设备工时、明细、分析和时间轴，独立读取近十二个月并保留缺值', async () => {
  setAdminSession()
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    if (url === detailUrl) return ok(source)
    if (url === '/api/v1/marking/report?view=monthly') {
      const periods = Array.from({ length: 12 }, (_, i) => ({
        ...(i === 11 ? totals : empty), period: '2025-' + String(i + 1).padStart(2, '0'),
      }))
      return ok({ ...source, start: '2025-01-01', end: '2025-12-31', tasks: [], periods })
    }
    throw new Error(String(url))
  })
  const view = mount(MarkingReportView, { global: { plugins: [createPinia()] } })
  await flushPromises()
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(view.findAll('th')).toHaveLength(7)
  expect(view.findAll('tbody tr')).toHaveLength(2)
  expect(view.findAll('tbody tr')[0].findAll('td').map(cell => cell.text())).toEqual([
    'S01', 'A02', 'A02-ZP01', '10.00', today.slice(5) + ' 08:30:00', today.slice(5) + ' 09:00:00', '00:30:00',
  ])
  expect(view.findAll('.pc-kpi-val strong').map(el => el.text())).toEqual(['20.00', '2', '01:00:00', '69.57'])
  const equipment = view.get('.equipment')
  expect(equipment.get('strong').text()).toBe('00:26:50')
  expect(equipment.get('.running dd').text()).toContain('00:18:40')
  expect(equipment.get('.running dd span').text()).toContain('00:09:00')
  expect(equipment.get('.idle dd').text()).toBe('00:02:00')
  expect(equipment.get('.error dd').text()).toBe('00:06:10')
  expect(equipment.findAll('.time-bar i').map(el => (el.element as HTMLElement).style.flexGrow)).toEqual(['1120', '120', '370'])
  expect(equipment.text()).not.toContain('%')
  expect(view.get('.cb-lead').text()).toContain('A02-ZP01')
  await view.findAll('tbody tr')[1].trigger('click')
  expect(view.get('.track.selected').text()).toContain('09:10')
  const monthly = view.findAll('[role="tab"]')[1]
  await monthly.trigger('focus')
  expect(monthly.attributes('aria-selected')).toBe('false')
  await monthly.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(view.findAll('tbody tr')).toHaveLength(12)
  expect(view.findAll('tbody tr')[0].findAll('td')[1].text()).toBe('20.00')
  expect(view.findAll('tbody tr')[1].findAll('td')[1].text()).toBe('—')
})

test('未配置与采集失败均不展示演示数值，重试从接口恢复', async () => {
  setAdminSession()
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(ok(null))
    .mockResolvedValueOnce(Response.json({ detail: '划线机采集失败' }, { status: 503 }))
    .mockResolvedValueOnce(ok(source))
  const view = mount(MarkingReportView, { global: { plugins: [createPinia()] } })
  await flushPromises()
  expect(view.text()).toContain('划线机接口未配置')
  expect(view.find('.pc-kpi-strip').exists()).toBe(false)
  await view.get('[data-slot="pc-submit"]').trigger('click')
  await flushPromises()
  expect(view.text()).toContain('划线机采集失败')
  expect(view.find('table').exists()).toBe(false)
  await view.get('[data-slot="pc-submit"]').trigger('click')
  await flushPromises()
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([detailUrl, detailUrl + '&refresh=true', detailUrl + '&refresh=true'])
  expect(view.get('.pc-kpi-val strong').text()).toBe('20.00')
})

test('分段未识别的任务计入总产量但不合并排名', () => {
  const unknown = { ...task, ship: '—', section: '—', length: 7 }
  const result = analyzeMarking(markingReport({
    ...source, tasks: [task, unknown, unknown], length: 24, seconds: 5400, sheets: 3,
  }))
  expect(result?.trace?.perSheet).toBe(8)
  expect(result?.display.findings.find(item => item.candidate_id === 'section')?.detail).toContain('S01 / A02')
  const missing = analyzeMarking(markingReport({ ...source, tasks: [unknown, unknown], length: 14 }))
  expect(missing?.display.findings.some(item => item.candidate_id === 'section')).toBe(false)
})
