// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import { queryClient } from '@/api/queryClient'
import { SidebarProvider } from '@/components/ui/sidebar'
import ReportChart from '@/components/reports/ReportChart.vue'
import PdmStatisticsView from '@/views/PdmStatisticsView.vue'

enableAutoUnmount(afterEach)
afterEach(() => {
  queryClient.clear()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

test('资料总览只展示两张完成率卡片和当前汇总，切换后仍能筛选和打开明细', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmStatisticsView },
  ] })
  await router.push({ name: 'pdm-statistics' })
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-18T16:30:00Z'))
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  const totals = { total: 4, completed: 3, on_time: 2, total_rate: 75, on_time_rate: 50 }
  const summaries = { equipment: totals, drawing: totals }
  const equipment = { key: 'equipment:summary', kind: 'equipment', title: '设备资料计划完成汇总表',
    scope_label: '所有项目', totals, rows: [{ category: '设备认可图', ...totals }] }
  const tables = [
    equipment,
    { ...equipment, key: 'equipment:all:project', group_label: '项目' },
    { ...equipment, key: 'equipment:all:profession', group_label: '专业' },
    { ...equipment, key: 'drawing:summary', kind: 'drawing', title: '详设图纸计划完成汇总表', rows: [{ category: '预审图', ...totals }] },
  ]
  const requests: { document_kinds: string[]; start_date: string; end_date: string }[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (String(url).includes('/report')) requests.push(JSON.parse(String(init.body)))
    const data = String(url).includes('/overview') ? summaries : String(url).includes('/options')
      ? { projects: [], professions: [] } : { group_by: 'summary', tables, summaries }
    return Response.json({ success: true, data })
  })
  const wrapper = mount(SidebarProvider, {
    attachTo: document.body, global: { plugins: [router, createPinia()] },
    slots: { default: () => [h('nav', { id: 'pdm-navigation' }), h(PdmStatisticsView)] },
  })
  await flushPromises()
  const cards = wrapper.findAll('[aria-pressed]')
  expect(cards).toHaveLength(2)
  function expectSummary(kind: string, category: string) {
    expect(wrapper.findAll('form').map(form => form.attributes('aria-label')))
      .toEqual([`${kind} · 所有项目汇总表筛选`])
    expect(wrapper.find('form [aria-label="开始时间"]').exists()).toBe(true)
    expect(wrapper.find('form [aria-label="结束时间"]').exists()).toBe(true)
    expect(wrapper.find(`form [aria-label="${kind}项目"]`).exists()).toBe(true)
    expect(wrapper.find(`form [aria-label="${kind}专业"]`).exists()).toBe(true)
    expect(wrapper.find('button[aria-label^="筛选"]').exists()).toBe(false)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.findAllComponents(ReportChart)).toHaveLength(1)
    expect(wrapper.getComponent(ReportChart).props('option')).toMatchObject({ xAxis: { name: '资料类型', data: [category] } })
  }
  expectSummary('设备资料', '设备认可图')
  await cards[1].trigger('click')
  await flushPromises()
  expectSummary('详设图纸', '预审图')
  await wrapper.get('form [aria-label="开始时间"]').trigger('click')
  await flushPromises()
  const day = Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '10')
  expect(day).toBeDefined()
  day!.click()
  await flushPromises()
  expect(requests).toHaveLength(1)
  await wrapper.get('form button[type="submit"]').trigger('click')
  await flushPromises()
  expect(requests[1]).toMatchObject({ document_kinds: ['drawing'], start_date: '2026-12-10', end_date: '2026-12-31' })
  expect(wrapper.get('section[aria-label="详设图纸 · 所有项目汇总表"] header').text()).toContain('2026-12-10')
  await cards[0].trigger('click')
  await flushPromises()
  expect(wrapper.get('form [aria-label="开始时间"]').text()).toContain('2026年12月01日')
  await cards[1].trigger('click')
  await flushPromises()
  expect(wrapper.get('form [aria-label="开始时间"]').text()).toContain('2026年12月10日')
  await wrapper.findAll('form button').find(button => button.text() === '重置')!.trigger('click')
  await flushPromises()
  expect(requests[2]).toMatchObject({ document_kinds: ['drawing'], start_date: '2026-12-01', end_date: '2026-12-31' })
  await cards[0].trigger('click')
  await flushPromises()
  expectSummary('设备资料', '设备认可图')
  await wrapper.get('[role="button"][aria-haspopup="dialog"]').trigger('click')
  await flushPromises()
  expect(document.querySelector('[role="dialog"] form')).toBeNull()
  expect(document.querySelector('[role="dialog"] table tbody')?.textContent).toContain('设备认可图')
})

test('项目页首次请求恢复账号选择，切换资料保留选择，明确的项目链接优先，确认全部项目清除默认值', async ({ onTestFinished }) => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmStatisticsView },
  ] })
  const visit = (project: string, type = '设备资料') => router.push({ name: 'pdm-statistics', query: { project, type } })
  await visit('')
  const projects = [{ value: 'p1', label: '海岳' }, { value: 'p2', label: '云帆' }, { value: 'p3', label: '远星' }]
  const requests: { equipment: { projects: string[] }; drawing: { projects: string[] } }[] = []
  const writes: string[][] = []
  let saved = ['p1', 'removed', 'p3']
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (String(url).includes('/project-preference')) {
      if (init.method === 'PUT') {
        saved = JSON.parse(String(init.body)).projects
        writes.push(saved)
      }
      return ok({ projects: saved })
    }
    if (String(url).includes('/options')) return ok({ projects })
    const body = JSON.parse(String(init.body))
    requests.push(body)
    const tables = projects.filter(p => !body.equipment.projects.length || body.equipment.projects.includes(p.value))
      .map(p => ({ kind: 'equipment', key: 'equipment:project:' + p.value, scope_label: p.label, rows: [] }))
    return ok({ group_by: 'project', tables, summaries: {} })
  })
  const wrapper = mount(SidebarProvider, {
    attachTo: document.body, global: { plugins: [router, createPinia()] },
    slots: { default: () => [h('nav', { id: 'pdm-navigation' }), h(PdmStatisticsView)] },
  })
  await flushPromises()
  const names = () => wrapper.findAll('[aria-label="对比项目"] li').map(item => item.text())
  expect(requests).toHaveLength(1)
  expect(requests[0]).toMatchObject({ equipment: { projects: ['p1', 'p3'] }, drawing: { projects: ['p1', 'p3'] } })
  expect(names()).toEqual(['海岳', '远星'])
  await visit('', '详设图纸')
  await flushPromises()
  expect(names()).toEqual(['海岳', '远星'])
  await visit('p2')
  await flushPromises()
  expect(names()).toEqual(['云帆'])
  expect(writes).toEqual([])
  await visit('')
  await flushPromises()
  await wrapper.get('[aria-label="选择项目"]').trigger('click')
  await flushPromises()
  const click = async (label: string) => {
    Array.from(document.querySelectorAll('button')).find(button => button.textContent?.trim() === label)!.click()
    await flushPromises()
  }
  await click('全部项目')
  expect(writes).toEqual([])
  await click('确定')
  expect(writes).toEqual([[]])
  expect(names()).toEqual(['海岳', '云帆', '远星'])
  expect(requests.at(-1)).toMatchObject({ equipment: { projects: [] }, drawing: { projects: [] } })
  const remove = async (name: string) => {
    await wrapper.get(`button[aria-label="移除项目 ${name}"]`).trigger('click')
    await flushPromises()
  }
  await remove('云帆')
  expect(writes.at(-1)).toEqual(['p1', 'p3'])
  expect(names()).toEqual(['海岳', '远星'])
  await remove('海岳')
  expect(names()).toEqual(['远星'])
  expect(requests.at(-1)).toMatchObject({ equipment: { projects: ['p3'] }, drawing: { projects: ['p3'] } })
  await remove('远星')
  expect(writes).toEqual([[], ['p1', 'p3'], ['p3'], []])
  expect(names()).toEqual(['海岳', '云帆', '远星'])
})
