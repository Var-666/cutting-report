// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import { createPinia } from 'pinia'
import { queryClient } from '@/api/queryClient'
import ReportChart from '@/components/reports/ReportChart.vue'
import PdmStatisticsView from '@/views/PdmStatisticsView.vue'

enableAutoUnmount(afterEach)
afterEach(() => {
  queryClient.clear()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test.for([
  { kind: 'equipment', type: '设备资料', categories: ['技术协议-按设备计', '技术协议-按协议计', '设备认可图', '设备工作资料', '设备完工资料'],
    all: '35 / 50', single: '5 / 10', multi: '30 / 40', counts: ['40', '30', '20'] },
  { kind: 'drawing', type: '详设图纸', categories: ['预审图', '送审图', '船东退审图', '船检退审图', 'O版图', '详设下发图', '完工图'],
    all: '49 / 70', single: '7 / 14', multi: '42 / 56', counts: ['56', '42', '28'] },
])('专业下的 $type 按所选项目实时汇总，复用区间数据，重置恢复全部', async (branch, { onTestFinished }) => {
  const { kind, type, categories } = branch
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmStatisticsView },
  ] })
  await router.push({ name: 'pdm-statistics', query: { profession: '内装', type } })
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-18T16:30:00Z'))
  const projects = [{ value: 'p0', label: '无资料' }, { value: 'p1', label: '海岳' }, { value: 'p2', label: '云帆' }]
  const requests: { start_date: string }[] = []
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body))
    if (String(url).includes('/options')) return Response.json({ success: true, data: {
      projects: body.kind === kind ? projects : [],
      professions: body.filters.projects[0] === 'p0' ? [] : [{ label: '内装', value: 'f1' }],
    } })
    requests.push(body)
    // Each category also has two documents without a project, one of which is complete.
    const rows = categories.flatMap(category => [
      { category, group_id: 'p1', group_name: '海岳', total: 2, completed: 1, on_time: 0, total_rate: 50, on_time_rate: 0 },
      { category, group_id: 'p2', group_name: '云帆', total: 6, completed: 5, on_time: 4, total_rate: 83.33, on_time_rate: 66.67 },
      { category, subtotal: true, total: 10, completed: 7, on_time: 5, total_rate: 70, on_time_rate: 50 },
    ])
    const totals = { total: 10 * categories.length, completed: 7 * categories.length, on_time: 5 * categories.length, total_rate: 70, on_time_rate: 50 }
    return Response.json({ success: true, data: {
      start_date: body.start_date, end_date: body.end_date, group_by: 'profession', summaries: { [kind]: totals },
      tables: [{ key: kind + ':profession:内装', kind, title: type + '计划完成汇总表',
        scope_label: '内装', group_label: '项目', rows, totals }],
    } })
  })
  const wrapper = mount(PdmStatisticsView, { attachTo: document.body,
    global: { plugins: [router, createPinia()] } })
  await flushPromises()
  const picker = wrapper.get(`[aria-label="${type}项目"]`)
  const metrics = () => wrapper.findAll('dl dd').map(item => item.text())
  const chart = () => wrapper.getComponent(ReportChart).props('option')
  const header = () => wrapper.get('.pdm-selection header').text()
  const badges = () => wrapper.findAll('header [aria-label="已选项目"] li').map(item => item.text())
  async function toggle(label: string) {
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(el => el.textContent?.includes(label))!.click()
    await flushPromises()
  }
  async function choose(label: string) {
    await picker.trigger('click')
    await flushPromises()
    await toggle(label)
    await picker.trigger('click')
    await flushPromises()
  }
  async function submit() {
    await wrapper.get('form').trigger('submit')
    await flushPromises()
  }
  expect(wrapper.findAll('form')).toHaveLength(1)
  expect(metrics()).toEqual([branch.all, '50.00%', '70.00%'])
  await picker.trigger('click')
  await flushPromises()
  await toggle('海岳')
  expect(badges()).toEqual(['海岳'])
  expect(header()).not.toContain('待查询')
  const optionNames = () => Array.from(document.querySelectorAll('[role="option"]'), el => el.textContent?.trim())
  expect(optionNames()).toEqual(['海岳', '无资料', '云帆'])
  expect(metrics()).toEqual([branch.single, '0.00%', '50.00%'])
  await toggle('云帆')
  expect(badges()).toEqual(['海岳', '云帆'])
  expect(header()).toContain('共 2 个项目')
  expect(optionNames()).toEqual(['海岳', '云帆', '无资料'])
  expect(metrics()).toEqual([branch.multi, '50.00%', '75.00%'])
  await toggle('海岳')
  expect(badges()).toEqual(['云帆'])
  expect(optionNames()).toEqual(['云帆', '无资料', '海岳'])
  expect(metrics().slice(1)).toEqual(['66.67%', '83.33%'])
  await toggle('云帆')
  expect(badges()).toEqual([])
  expect(header()).toContain('全部项目')
  expect(metrics()[0]).toBe(branch.all)
  await toggle('海岳')
  await picker.trigger('click')
  await flushPromises()
  expect(metrics()).toEqual([branch.single, '0.00%', '50.00%'])
  expect(wrapper.get('.pdm-selection header').text()).toContain('海岳')
  await choose('云帆')
  expect(badges()).toEqual(['海岳', '云帆'])
  expect(requests).toHaveLength(1)
  expect(metrics()).toEqual([branch.multi, '50.00%', '75.00%'])
  expect(chart()).toMatchObject({ series: [{ data: categories.map(() => 50) }, { data: categories.map(() => 75) }] })
  await wrapper.get('[aria-label="开始时间"]').trigger('click')
  await flushPromises()
  Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '10')!.click()
  await flushPromises()
  await choose('海岳')
  expect(metrics().slice(1)).toEqual(['66.67%', '83.33%'])
  expect(header()).not.toContain('2026-12-01')
  expect(wrapper.get('[aria-label="开始时间"]').text()).toContain('2026年12月10日')
  expect(requests).toHaveLength(1)
  await choose('海岳')
  await submit()
  expect(requests[1]).toMatchObject({ start_date: '2026-12-10', document_kinds: [kind], [kind]: { professions: ['f1'], projects: [] } })
  await wrapper.get('[aria-haspopup="dialog"][role="button"]').trigger('click')
  await flushPromises()
  expect(document.querySelector('[role="dialog"] table')?.textContent).toContain('内装 · 已选 2 个项目')
  expect(document.querySelector('[role="dialog"] table')?.textContent).toContain('2026-12-10 ～ 2026-12-19')
  expect(Array.from(document.querySelectorAll('tfoot tr > *'), cell => cell.textContent)).toEqual(['总计', ...branch.counts, '50.00%', '75.00%'])
  Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '关闭')!.click()
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '重置')!.trigger('click')
  await flushPromises()
  expect(metrics()).toEqual([branch.all, '50.00%', '70.00%'])
  expect(badges()).toEqual([])
  expect(header()).toContain('全部项目')
  expect(header()).not.toContain('2026-12-01')
  expect(wrapper.get('[aria-label="开始时间"]').text()).toContain('2026年12月01日')
  expect(wrapper.get('[aria-label="结束时间"]').text()).toContain('2026年12月19日')
  await choose('无资料')
  expect(metrics()).toEqual(['0 / 0', '—', '—'])
  expect(requests).toHaveLength(2)
})
