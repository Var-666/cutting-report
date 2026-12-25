// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, expect, onTestFinished, test, vi } from 'vitest'
import { queryClient } from '@/api/queryClient'
import ReportChart from '@/components/reports/ReportChart.vue'
import PdmStatisticsView from '@/views/PdmStatisticsView.vue'

enableAutoUnmount(afterEach)
beforeEach(() => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
})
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
  const projects = [{ value: 'a', label: '海岳 · H2601' }, { value: 'b', label: '云帆 · H2602' }]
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
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (String(url).includes('/overview')) return ok(summaries)
    const body = JSON.parse(String(init.body))
    if (String(url).includes('/options')) {
      const professions = [{ value: 'f1', label: '外舾' }, { value: 'f2', label: '电气' }]
      return ok({ projects, professions: body.filters.projects.join() === 'a' ? professions.slice(0, 1) : professions })
    }
    requests.push(body)
    const filtered = tables.map(table => {
      const { projects: selected = [], professions = [] } = body[table.kind]
      if (!selected.length && !professions.length) return table
      const ids = professions.length ? professions : selected
      const completed = ids.length === 2 ? 2 : ids[0] === 'a' || ids[0] === 'f1' ? 1 : 4
      const counts = { total: 4, completed, on_time: 1, total_rate: completed * 25, on_time_rate: 25 }
      return { ...table, totals: counts, rows: table.rows.map(row => ({ ...row, ...counts })) }
    })
    return ok({ group_by: 'summary', tables: filtered, summaries })
  })
  const wrapper = mount(PdmStatisticsView, {
    attachTo: document.body, global: { plugins: [router, createPinia()] },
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
  expectSummary('设备资料', '设备认可资料')
  await cards[1].trigger('click')
  await flushPromises()
  expectSummary('详设图纸', '详设预审图')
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
  const header = () => wrapper.get('.pdm-report-panel header')
  expect(header().text()).not.toContain('实际日期')
  expect(header().text()).not.toContain('2026-12-10')
  expect(header().text()).toContain('所有项目')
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
  expectSummary('设备资料', '设备认可资料')
  await wrapper.get('[role="button"][aria-haspopup="dialog"]').trigger('click')
  await flushPromises()
  expect(document.querySelector('[role="dialog"] form')).toBeNull()
  expect(document.querySelector('[role="dialog"] table tbody')?.textContent).toContain('设备认可资料')
  Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '关闭')!.click()
  await flushPromises()

  const types = wrapper.get('form [aria-label="设备资料资料类型"]')
  await types.trigger('click')
  await flushPromises()
  const options = Array.from(document.querySelectorAll<HTMLElement>('[role="option"]'))
  expect(options.map(option => option.textContent?.trim())).toEqual(['设备审批表', '设备技术协议', '设备认可资料', '设备工作资料', '设备完工资料'])
  options[0].click()
  await flushPromises()
  await types.trigger('click')
  await wrapper.get('form button[type="submit"]').trigger('click')
  await flushPromises()
  expect(requests.at(-1)).toMatchObject({ equipment: { types: ['设备技术协议-按设备统计'] } })

  await types.trigger('click')
  await flushPromises()
  const updated = document.querySelectorAll<HTMLElement>('[role="option"]')
  updated[0].click()
  await flushPromises()
  updated[1].click()
  await flushPromises()
  await types.trigger('click')
  await wrapper.get('form button[type="submit"]').trigger('click')
  await flushPromises()
  expect(requests.at(-1)).toMatchObject({ equipment: { types: ['设备技术协议-按单协议统计'] } })

  const badges = () => header().findAll('[aria-label="已选项目"] li').map(item => item.text())
  const expectRate = (total: number) => expect(wrapper.getComponent(ReportChart).props('option'))
    .toMatchObject({ series: [{ name: '按时完成率' }, { name: '总完成率', data: [total] }] })
  async function action(name: string) {
    Array.from(document.querySelectorAll('button')).find(item => item.textContent?.trim() === name)!.click()
    await flushPromises()
  }
  async function toggleOption(label: string) {
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(item => item.textContent?.trim() === label)!.click()
    await flushPromises()
  }
  for (const [index, kind] of ['设备资料', '详设图纸'].entries()) {
    await cards[index].trigger('click')
    expect(badges()).toEqual([])
    await wrapper.get('form [aria-label="开始时间"]').trigger('click')
    await flushPromises()
    Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '10')!.click()
    await flushPromises()
    const picker = wrapper.get(`form [aria-label="${kind}项目"]`)
    await picker.trigger('click')
    await flushPromises()
    await toggleOption('海岳 · H2601')
    expect(badges()).toEqual(['海岳 · H2601'])
    const branch = index === 0 ? 'equipment' : 'drawing'
    expect(requests.at(-1)).toMatchObject({
      document_kinds: [branch], start_date: '2026-12-01', [branch]: { projects: ['a'] },
    })
    expectRate(25)
    await toggleOption('云帆 · H2602')
    expectRate(50)
    expect(badges()).toEqual(['海岳 · H2601', '云帆 · H2602'])
    expect(header().text()).toContain('共 2 个项目')
    await toggleOption('海岳 · H2601')
    expect(badges()).toEqual(['云帆 · H2602'])
    expectRate(100)
    await picker.trigger('click')
    const profession = wrapper.get(`form [aria-label="${kind}专业"]`)
    await profession.trigger('click')
    await flushPromises()
    await toggleOption('外舾')
    expectRate(25)
    expect(requests.at(-1)).toMatchObject({
      document_kinds: [branch], start_date: '2026-12-01',
      [branch]: { projects: ['b'], professions: ['f1'], responsible_people: null },
    })
    await toggleOption('电气')
    expectRate(50)
    await toggleOption('外舾')
    expectRate(100)
    expect(requests.at(-1)).toMatchObject({ [branch]: { projects: ['b'], professions: ['f2'] } })
    await action('全选')
    expectRate(50)
    await action('清空')
    expectRate(100)
    expect(badges()).toEqual(['云帆 · H2602'])
    await toggleOption('电气')
    await profession.trigger('click')
    await picker.trigger('click')
    await flushPromises()
    await toggleOption('海岳 · H2601')
    expectRate(100)
    await toggleOption('云帆 · H2602')
    expect(profession.text()).toBe('全部')
    expectRate(25)
    await action('清空')
    expect(badges()).toEqual([])
    expectRate(75)
    expect(wrapper.get('form [aria-label="开始时间"]').text()).toContain('2026年12月10日')
    await picker.trigger('click')
  }
})

test('项目页首次请求恢复账号选择，切换资料保留选择，明确的项目链接优先，点击全部项目直接清除默认值', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmStatisticsView },
  ] })
  const visit = (project: string | string[], type = '设备资料') => router.push({ name: 'pdm-statistics', query: { project, type } })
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
  const wrapper = mount(PdmStatisticsView, {
    attachTo: document.body, global: { plugins: [router, createPinia()] },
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
  expect(writes).toEqual([[]])
  expect(names()).toEqual([])
  expect(requests.at(-1)).toMatchObject({ equipment: { projects: [] }, drawing: { projects: [] } })
  for (const name of ['海岳', '远星']) {
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(item => item.textContent?.trim() === name)!.click()
    await flushPromises()
  }
  await wrapper.get('[aria-label="选择项目"]').trigger('click')
  await flushPromises()
  const remove = async (name: string) => {
    await wrapper.get(`button[aria-label="移除项目 ${name}"]`).trigger('click')
    await flushPromises()
  }
  expect(writes.at(-1)).toEqual(['p1', 'p3'])
  expect(names()).toEqual(['海岳', '远星'])
  await remove('海岳')
  expect(names()).toEqual(['远星'])
  expect(requests).toHaveLength(2) // Both project removals reuse the loaded reports.
  await remove('远星')
  expect(writes).toEqual([[], ['p1'], ['p1', 'p3'], ['p3'], []])
  expect(names()).toEqual([])

  const clearSelection = () => wrapper.findAll('header button').find(button => button.text() === '清空选择')
  expect(clearSelection()).toBeUndefined()
  await visit(['p1', 'p3'])
  await flushPromises()
  expect(names()).toEqual(['海岳', '远星'])
  await clearSelection()!.trigger('click')
  await flushPromises()
  expect(writes.slice(5)).toEqual([[]])
  expect(router.currentRoute.value.query.project).toBe('')
  expect(clearSelection()).toBeUndefined()
  expect(names()).toEqual([])
  expect(wrapper.get('[aria-label="选择项目"]').text()).toBe('全部项目')
})

test('项目连续勾选和取消时立即生效，慢请求不覆盖后续选择，保存失败可重试', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmStatisticsView },
  ] })
  await router.push({ name: 'pdm-statistics', query: { project: 'p1', type: '详设图纸' } })
  const projects = [{ value: 'p1', label: '海岳' }, { value: 'p2', label: '云帆' }, { value: 'p3', label: '远星' }]
  const writes: string[][] = []
  let finish!: () => void
  const firstSave = new Promise<void>(resolve => { finish = resolve })
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (String(url).includes('/options')) return ok({ projects })
    if (init.method === 'PUT') {
      const body = JSON.parse(String(init.body))
      writes.push(body.projects)
      if (writes.length === 1) await firstSave
      else if (writes.length === 2) return Response.json({ success: false, message: '保存失败' }, { status: 500 })
      return ok(body)
    }
    return ok({ group_by: 'project', tables: [], summaries: {} })
  })
  const view = mount(PdmStatisticsView, { attachTo: document.body, global: { plugins: [router, createPinia()] } })
  await flushPromises()
  const picker = view.get('[aria-label="选择项目"]')
  const names = () => view.findAll('[aria-label="对比项目"] li').map(item => item.text())
  const toggle = async (name: string) => {
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(item => item.textContent?.trim() === name)!.click()
    await flushPromises()
  }
  await picker.trigger('click')
  await flushPromises()
  expect(Array.from(document.querySelectorAll('button')).some(button => button.textContent?.includes('确定'))).toBe(false)
  await toggle('云帆')
  expect(names()).toEqual(['海岳', '云帆'])
  await toggle('海岳')
  expect(names()).toEqual(['云帆'])
  await picker.trigger('click')
  await flushPromises()
  expect(names()).toEqual(['云帆'])
  expect(writes).toEqual([['p1', 'p2']])
  finish()
  await flushPromises()
  expect(writes).toEqual([['p1', 'p2'], ['p2']])
  expect(names()).toEqual(['云帆'])
  expect(view.get('[role="alert"]').text()).toContain('项目选择保存失败')
  await view.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(writes).toEqual([['p1', 'p2'], ['p2'], ['p2']])
  expect(view.find('[role="alert"]').exists()).toBe(false)
  expect(router.currentRoute.value.query.project).toEqual(['p2'])
  expect(names()).toEqual(['云帆'])
})

test.each(['离开页面', '切换专业'])('最后一次取消项目后立即%s，重新进入时恢复最终保存的项目', async exit => {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmStatisticsView },
  ] })
  const visit = (type: string) => router.push({ name: 'pdm-statistics', query: { project: '', type } })
  const projects = [{ value: 'p1', label: '海岳' }, { value: 'p2', label: '云帆' }]
  let saved = ['p1', 'p2']
  let finish!: () => void
  const saving = new Promise<void>(resolve => { finish = resolve })
  const writes: string[][] = []
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (String(url).includes('/project-preference')) {
      if (init.method === 'PUT') {
        const ids = JSON.parse(String(init.body)).projects
        writes.push(ids)
        await saving
        saved = ids
      }
      return ok({ projects: saved })
    }
    if (String(url).includes('/options')) return ok({ projects })
    return ok({ group_by: 'project', tables: [], summaries: {} })
  })
  const mountPage = () => mount(PdmStatisticsView, { attachTo: document.body, global: { plugins: [router, createPinia()] } })
  await visit('设备资料')
  const first = mountPage()
  await flushPromises()
  await first.get('[aria-label="移除项目 海岳"]').trigger('click')
  await flushPromises()
  expect(writes).toEqual([['p2']])
  if (exit === '离开页面') first.unmount()
  else {
    await router.push({ name: 'pdm-statistics', query: { profession: '总体', type: '设备资料' } })
    await flushPromises()
  }
  await visit('详设图纸')
  const next = exit === '离开页面' ? mountPage() : first
  await flushPromises()
  expect(next.find('[aria-label="对比项目"]').exists()).toBe(false)
  finish()
  await flushPromises()
  expect(next.findAll('[aria-label="对比项目"] li').map(item => item.text())).toEqual(['云帆'])
  expect(next.get('[aria-label="选择项目"]').text()).toBe('云帆')
  expect(writes).toEqual([['p2']])
})
