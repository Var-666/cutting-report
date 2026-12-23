// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { example, markingReport } from '@/components/marking/report'
import { analyzeSample } from '@/components/marking/analysis'
import MarkingReportView from '@/views/MarkingReportView.vue'
import { setDeviceCatalog, deviceSelection } from '@/state/deviceContext'
import { useRouteStore } from '@/store/modules/route'
import { resetAppState, setAdminSession, setMemberSession } from '../../fixtures/appState'
import SidebarLinesSection from '@/layouts/modules/SidebarLinesSection.vue'
import { SidebarProvider } from '@/components/ui/sidebar'
import { h } from 'vue'

enableAutoUnmount(afterEach)
afterEach(resetAppState)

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

test('划线长度按完工小时计，跨小时加工时间按实际区间切分，同名程序分别计数', () => {
  const task = { ...example.tasks[0], start: 30600, end: 32400, length: 10 }
  const source = { ...example, tasks: [task, { ...task, start: 33000, end: 34800 }] }
  const report = markingReport(source, source.date, source.date)
  expect(report.hours.map(h => [h.tick, h.length, h.minutes])).toEqual([['08:00', 0, 30], ['09:00', 20, 30]])
  expect(report.seconds).toBe(3600)
  expect(analyzeSample(report)?.trace).toMatchObject({ average: 20, perSheet: 10 })
})

test('无数据区间不套用样本日或厂家稼动率，月度数据与筛选独立', () => {
  const empty = markingReport(example, '2026-11-01', '2026-11-30')
  expect(empty).toMatchObject({ length: null, seconds: null, utilization: null, timeSample: null, tasks: [] })
  expect(analyzeSample(empty)).toBeNull()
  expect(empty.months).toHaveLength(12)
  expect(empty.months[10].reading).toBeNull()
  expect(empty.months[11].reading).toEqual(example.month)
  const month = markingReport(example, '2026-12-01', example.date)
  expect(month).toMatchObject({ length: 13683.9, utilization: 31.47, seconds: null })
  expect(analyzeSample(month)?.trace).toBeUndefined()
})

test('时段稼动率按运行、空闲和故障之和计算，划线不重复计时，零开机时间不计算比率', () => {
  const sample = markingReport(example, example.date, example.date)
  expect(sample.timeSample?.powered).toBe(1610)
  expect(sample.timeSample?.utilization).toBeCloseTo(69.57)
  expect(sample.utilization).toBe(37.23)
  const stopped = { ...example, timeSample: { time: '12:00:00', running: 0, idle: 0, error: 0, marking: 0 } }
  expect(markingReport(stopped, example.date, example.date).timeSample).toMatchObject({ powered: 0, utilization: null })
})

test('网页直接展示四条任务和分析，选择任务时联动时间轴，月份缺值不显示为零', async () => {
  const view = mount(MarkingReportView, { global: { plugins: [createPinia()] } })
  expect(view.findAll('th')).toHaveLength(7)
  expect(view.get('.rs-tab-bar').text()).not.toContain('北京时间')
  expect(view.findAll('tbody tr')[0].findAll('td')[3].text()).toBe('235.78')
  expect(view.findAll('tbody tr')).toHaveLength(4)
  expect(view.findAll('.pc-kpi-val strong').map(el => el.text())).toEqual(['543.79', '4', '03:17:44', '37.23'])
  expect(view.get('.equipment time').text()).toBe('12-17 13:31:02')
  const equipment = view.get('.equipment')
  expect(equipment.get('strong').text()).toBe('00:26:50')
  expect(equipment.get('.running dd').text()).toContain('00:18:40')
  expect(equipment.get('.running dd span').text()).toContain('00:09:00')
  expect(equipment.get('.idle dd').text()).toBe('00:02:00')
  expect(equipment.get('.error dd').text()).toBe('00:06:10')
  expect(equipment.findAll('.time-bar i').map(el => (el.element as HTMLElement).style.flexGrow)).toEqual(['1120', '120', '370'])
  expect(equipment.text()).not.toContain('%')
  expect(view.get('.cb-lead').text()).toContain('B02-ZPW2A')
  await view.findAll('tbody tr')[1].trigger('click')
  expect(view.get('.track.selected').text()).toContain('B02-ZPW2A')
  await view.findAll('[role="tab"]')[1].trigger('click')
  expect(view.findAll('tbody tr')).toHaveLength(12)
  expect(view.findAll('tbody tr')[1].findAll('td')[1].text()).toBe('—')
})
