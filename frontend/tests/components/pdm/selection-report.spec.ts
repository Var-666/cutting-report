// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import { createPinia } from 'pinia'
import { queryClient } from '@/api/queryClient'
import ReportChart from '@/components/reports/ReportChart.vue'
import PdmSelectionReport from '@/components/pdm/PdmSelectionReport.vue'
import { pdmSelection } from '@/utils/pdmNavigation'

const report = {
  group_by: 'profession',
  start_date: '2026-12-01',
  end_date: '2026-12-19',
  meta: {},
  summaries: {},
  tables: [{
    key: 'equipment:profession:内装', kind: 'equipment', title: '设备资料计划完成汇总表', scope_label: '内装', group_label: '项目',
    totals: { total: 3, completed: 2, on_time: 1, on_time_rate: 33.33, total_rate: 66.67 },
    rows: [
      { category: '技术协议-按设备计', total: 1, completed: 1, on_time: 0, total_rate: 100, on_time_rate: 0, subtotal: true },
      { category: '技术协议-按协议计', group_name: '海岳', group_id: 'p1', total: 1, completed: 1, on_time: 1, on_time_rate: 100, total_rate: 100 },
      { category: '技术协议-按协议计', group_name: '云帆', group_id: 'p2', total: 1, completed: 0, on_time: 0, on_time_rate: 0, total_rate: 0 },
      { category: '技术协议-按协议计', group_name: '', group_id: '', total: 2, completed: 1, on_time: 1, on_time_rate: 50, total_rate: 50, subtotal: true },
      ...['设备认可图', '设备工作资料', '设备完工资料'].map(category => ({
        category, total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null, subtotal: true,
      })),
    ],
  }],
}

enableAutoUnmount(afterEach)
afterEach(() => {
  queryClient.clear()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('专业统计的区间先暂存，查询和重置后明细跟随已应用区间', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmSelectionReport },
  ] })
  await router.push({ name: 'pdm-statistics' })
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-18T16:30:00Z'))
  const selection = pdmSelection({ profession: '内装', type: '设备资料' }, {
    equipment: { professions: [{ label: '内装', value: 'f1' }] }, drawing: undefined,
  })!
  const requests: Array<{ start_date: string; end_date: string }> = []
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (String(url).includes('/options')) return Response.json({ success: true, data: { professions: [{ label: '内装', value: 'f1' }] } })
    const body = JSON.parse(String(init.body))
    requests.push(body)
    return Response.json({ success: true, data: { ...report, start_date: body.start_date, end_date: body.end_date } })
  })
  const wrapper = mount(PdmSelectionReport, {
    attachTo: document.body,
    props: { ...selection, projects: [] },
    global: { plugins: [router, createPinia()] },
  })
  async function click(text: string) {
    const button = Array.from(document.querySelectorAll('button')).find(item => item.textContent?.trim() === text)
    expect(button).toBeDefined()
    button!.click()
    await flushPromises()
  }
  await flushPromises()
  expect(document.querySelector('table')).toBeNull()
  expect(wrapper.getComponent(ReportChart).props('option')).toMatchObject({
    xAxis: { name: '资料类型', data: ['设备技术协议-按设备统计', '设备技术协议-按单协议统计', '设备认可资料', '设备工作资料', '设备完工资料'] },
    series: [
      { name: '按时完成率', data: [0, 50, null, null, null] },
      { name: '总完成率', data: [100, 50, null, null, null] },
    ],
  })
  expect(requests[0]).toMatchObject({ start_date: '2026-12-01', end_date: '2026-12-19' })
  expect(wrapper.find('.pdm-selection > header button').exists()).toBe(false)
  async function chooseDay(label: string, day: string) {
    await wrapper.get(`[aria-label="${label}"]`).trigger('click')
    await flushPromises()
    await click(day)
  }
  await chooseDay('开始时间', '10')
  await chooseDay('结束时间', '16')
  expect(requests).toHaveLength(1)
  await click('查询')
  expect(requests).toHaveLength(2)
  const { start_date, end_date } = requests[1]
  expect([start_date, end_date]).toEqual(['2026-12-10', '2026-12-16'])
  await wrapper.get('[role="button"][aria-haspopup="dialog"]').trigger('click')
  await flushPromises()
  const table = () => document.querySelector('[role="dialog"] table')?.textContent
  expect(table()).toContain(start_date + ' ～ ' + end_date)
  expect(table()).not.toContain('项目')
  expect(table()).not.toContain('海岳')
  const rows = document.querySelectorAll<HTMLTableRowElement>('[role="dialog"] tbody tr')
  expect(rows).toHaveLength(5)
  expect(Array.from(rows[1].cells, cell => cell.textContent)).toEqual(['设备技术协议-按单协议统计', '2', '1', '1', '50.00%', '50.00%'])
  expect(rows[2].cells[5].textContent).toBe('—')
  expect(Array.from(document.querySelectorAll('[role="dialog"] tfoot tr > *'), cell => cell.textContent))
    .toEqual(['总计', '3', '2', '1', '33.33%', '66.67%'])
  await click('关闭')
  await click('重置')
  await wrapper.get('[role="button"][aria-haspopup="dialog"]').trigger('keydown.enter')
  await flushPromises()
  expect(table()).toContain('2026-12-01 ～ 2026-12-19')
})

test('项目多选确认后统一查询，两组图按同一项目顺序对比，明细只含当前类别', async ({ onTestFinished }) => {
  // jsdom does not implement the scrolling used for keyboard focus in Reka's Listbox.
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  const projects = [{ value: 'p1', label: '海岳' }, { value: 'p2', label: '远星' }]
  const directory = { equipment: { projects }, drawing: { projects } }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmSelectionReport },
  ] })
  await router.push({ name: 'pdm-statistics', query: { project: 'p1' } })
  const requests: { equipment: { projects: string[] }; drawing: { projects: string[] } }[] = []
  const saved: string[][] = []
  const categories = {
    equipment: ['技术协议-按设备计', '技术协议-按协议计', '设备认可图', '设备工作资料', '设备完工资料'],
    drawing: ['预审图', '送审图', '船东退审图', '船检退审图', 'O版图', '详设下发图', '完工图'],
  }
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (String(url).includes('/options')) return Response.json({ success: true, data: { projects } })
    const body = JSON.parse(String(init.body))
    if (init.method === 'PUT') {
      saved.push(body.projects)
      return Response.json({ success: true, data: body })
    }
    requests.push(body)
    const tables = (['equipment', 'drawing'] as const).flatMap(kind =>
      [...projects].reverse().filter(p => (!body[kind].projects.length || body[kind].projects.includes(p.value)) && !(kind === 'drawing' && p.value === 'p2')).map(p => {
        const counts = p.value === 'p1'
          ? { total: 4, completed: 3, on_time: 2, total_rate: 75, on_time_rate: 50 }
          : { total: 1, completed: 1, on_time: 0, total_rate: 100, on_time_rate: 0 }
        return { key: kind + ':project:' + p.value, kind, scope_label: p.label, group_label: '专业',
          rows: categories[kind].flatMap((category, index) => {
            const empty = { total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null }
            const hull = index === 0 && p.value === 'p1'
            return [
              { ...(hull ? empty : counts), category, group_name: '内装' },
              { ...(hull ? counts : empty), category, group_name: '船体' },
              { ...empty, category, group_name: '电气' },
              { ...counts, category, subtotal: true, group_name: '总计' },
            ]
          }) }
      }))
    const summaries = {
      equipment: body.equipment.projects.length === 1
        ? { total: 20, completed: 15, on_time: 10, total_rate: 75, on_time_rate: 50 }
        : { total: 25, completed: 20, on_time: 10, total_rate: 80, on_time_rate: 40 },
      drawing: { total: 28, completed: 21, on_time: 14, total_rate: 75, on_time_rate: 50 },
    }
    return Response.json({ success: true, data: { ...report, group_by: 'project', tables, summaries } })
  })
  const props = () => ({ ...pdmSelection(router.currentRoute.value.query, directory)!, projects })
  const wrapper = mount(PdmSelectionReport, {
    attachTo: document.body, props: props(), global: { plugins: [router, createPinia()] },
  })
  await flushPromises()
  const charts = () => wrapper.findAllComponents(ReportChart)
  async function openProfessionDetails() {
    expect(wrapper.find('table').exists()).toBe(false)
    await wrapper.get('[role="button"][aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    const table = document.querySelector<HTMLTableElement>('[role="dialog"] table')!
    const cells = (row: HTMLTableRowElement) => Array.from(row.cells, cell => cell.textContent?.trim())
    expect(cells(table.tHead!.rows[1])).toEqual(['资料类型', '专业', '图纸总数', '已完成数', '按计划完成数', '完成率'])
    expect(cells(table.tHead!.rows[2])).toEqual(['按时完成率', '总完成率'])
    const rows = Array.from(table.tBodies[0].rows, cells)
    Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '关闭')!.click()
    await flushPromises()
    return rows
  }
  const names = () => wrapper.findAll('header [aria-label="对比项目"] li').map(item => item.text())
  expect(names()).toEqual(['海岳'])
  expect(await openProfessionDetails()).toEqual([
    ['设备资料', '内装', '16', '12', '8', '50.00%', '75.00%'],
    ['船体', '4', '3', '2', '50.00%', '75.00%'],
    ['电气', '0', '0', '0', '—', '—'],
    ['总计', '20', '15', '10', '50.00%', '75.00%'],
  ])
  expect(charts()).toHaveLength(6)
  expect(charts()[1].props('option')).toMatchObject({ xAxis: { data: ['海岳'] } })
  await wrapper.get('[aria-label="选择项目"]').trigger('click')
  await flushPromises()
  const option = Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(el => el.textContent?.includes('远星'))
  option!.click()
  await flushPromises()
  expect(names()).toEqual(['海岳', '远星'])
  expect(requests).toHaveLength(1)
  expect(saved).toEqual([])
  expect(charts()[1].props('option')).toMatchObject({ xAxis: { data: ['海岳'] } })
  const confirm = Array.from(document.querySelectorAll('button')).find(el => el.textContent?.includes('确定（2）'))
  confirm!.click()
  await flushPromises()
  expect(saved).toEqual([['p1', 'p2']])
  expect(router.currentRoute.value.query.project).toEqual(['p1', 'p2'])
  await wrapper.setProps(props())
  await flushPromises()
  expect(names()).toEqual(['海岳', '远星'])
  expect(requests[1]).toMatchObject({ group_by: 'project', equipment: { projects: ['p1', 'p2'] }, drawing: { projects: ['p1', 'p2'] } })
  expect(charts()[0].props('option')).toMatchObject({
    xAxis: { name: '专业', data: ['内装', '船体', '电气'] },
    series: [
      { type: 'bar', name: '按时完成率', data: [expect.closeTo(38.10), 50, null] },
      { type: 'bar', name: '总完成率', data: [expect.closeTo(80.95), 75, null] },
    ],
  })
  expect(await openProfessionDetails()).toEqual([
    ['设备资料', '内装', '21', '17', '8', '38.10%', '80.95%'],
    ['船体', '4', '3', '2', '50.00%', '75.00%'],
    ['电气', '0', '0', '0', '—', '—'],
    ['总计', '25', '20', '10', '40.00%', '80.00%'],
  ])
  expect(charts()[1].props('option')).toMatchObject({
    xAxis: { name: '项目', data: ['海岳', '远星'] }, series: [{ data: [50, 0] }, { data: [75, 100] }],
  })
  await wrapper.findAll('[role="button"][aria-haspopup="dialog"]')[1].trigger('click')
  await flushPromises()
  const rows = document.querySelectorAll<HTMLTableRowElement>('[role="dialog"] tbody tr')
  expect(rows).toHaveLength(3)
  expect(rows[0].textContent).toContain('设备技术协议-按设备统计')
  expect(Array.from(rows[2].cells, cell => cell.textContent)).toEqual(['总计', '5', '4', '2', '40.00%', '80.00%'])
  Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '关闭')!.click()
  await flushPromises()
  expect(wrapper.find('[role="tablist"]').exists()).toBe(false)
  await router.push({ name: 'pdm-statistics', query: { project: ['p1', 'p2'], type: '详设图纸' } })
  await wrapper.setProps(props())
  expect(wrapper.findAll('article h3').map(heading => heading.text())).toEqual(categories.drawing)
  expect(charts()).toHaveLength(7)
  expect(names()).toEqual(['海岳', '远星'])
  for (const chart of charts()) {
    expect(chart.props('option')).toMatchObject({
      xAxis: { name: '项目', data: ['海岳', '远星'] }, series: [{ data: [50, null] }, { data: [75, null] }],
    })
  }
  await router.push({ name: 'pdm-statistics', query: { project: ['p1', 'p2'], type: '设备资料' } })
  await wrapper.setProps(props())
  await flushPromises()
  expect(charts()).toHaveLength(6)
  expect(names()).toEqual(['海岳', '远星'])
  expect(requests).toHaveLength(2)
  await router.push({ name: 'pdm-statistics', query: { project: '', type: '详设图纸' } })
  await wrapper.setProps(props())
  await flushPromises()
  expect(charts()).toHaveLength(7)
  expect(names()).toEqual(['远星', '海岳'])
  expect(charts()[0].props('option')).toMatchObject({ xAxis: { data: names() } })
})

test('项目页专业汇总与五张分类图独立查询和重置，明细沿用各自区间', async ({ onTestFinished }) => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-18T16:30:00Z'))
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  const projects = [{ value: 'p1', label: '海岳' }]
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmSelectionReport },
  ] })
  await router.push({ name: 'pdm-statistics', query: { project: 'p1', type: '设备资料' } })
  const selection = pdmSelection(router.currentRoute.value.query, { equipment: { projects }, drawing: { projects } })!
  const requests: { start_date: string; equipment: { levels: string[] } }[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (String(url).includes('/options')) return Response.json({ success: true, data: { projects, levels: [{ value: 'A', label: 'A' }] } })
    const body = JSON.parse(String(init.body))
    requests.push(body)
    const total = body.equipment.levels.length ? 2 : body.start_date === '2026-12-10' ? 4 : 8
    const counts = { total, completed: 1, on_time: 1, on_time_rate: 100 / total, total_rate: 100 / total }
    const rows = ['技术协议-按设备计', '技术协议-按协议计', '设备认可图', '设备工作资料', '设备完工资料'].flatMap(category => [
      { ...counts, category, group_name: '船体' }, { ...counts, category, group_name: '总计', subtotal: true },
    ])
    const totals = { ...counts, total: total * 5, completed: 5, on_time: 5 }
    const tables = [{ key: 'equipment:project:p1', kind: 'equipment', scope_label: '海岳', group_label: '专业', rows, totals }]
    return Response.json({ success: true, data: { ...report, group_by: 'project', tables,
      summaries: { equipment: totals }, start_date: body.start_date, end_date: body.end_date } })
  })
  const wrapper = mount(PdmSelectionReport, { attachTo: document.body, props: { ...selection, projects },
    global: { plugins: [router, createPinia()] } })
  await flushPromises()
  const summary = wrapper.get('section[aria-label="设备资料专业汇总"]')
  const categories = wrapper.get('section[aria-label="各项目分类对比"]')
  function expectRates(summaryRate: number, categoryRate: number) {
    const charts = wrapper.findAllComponents(ReportChart)
    expect(charts).toHaveLength(6)
    charts.forEach((chart, index) => {
      const rate = index === 0 ? summaryRate : categoryRate
      expect(chart.props('option')).toMatchObject({ series: [{ data: [rate] }, { data: [rate] }] })
    })
  }
  const click = async (selector: string, text: string) => {
    const target = Array.from(document.querySelectorAll<HTMLElement>(selector)).find(item => item.textContent?.trim() === text)
    expect(target).toBeDefined()
    target!.click()
    await flushPromises()
  }
  expect(requests).toHaveLength(1)
  await summary.get('[aria-label="开始时间"]').trigger('click')
  await flushPromises()
  await click('button', '10')
  await categories.get('[aria-label="设备资料设备等级"]').trigger('click')
  await flushPromises()
  await click('[role="option"]', 'A')
  await categories.get('[aria-label="设备资料设备等级"]').trigger('click')
  expect(requests).toHaveLength(1)
  await summary.get('form').trigger('submit')
  await flushPromises()
  expect(requests[1]).toMatchObject({ start_date: '2026-12-10', equipment: { levels: [] } })
  expectRates(25, 12.5)
  await categories.get('form').trigger('submit')
  await flushPromises()
  expect(requests[2]).toMatchObject({ start_date: '2026-12-01', equipment: { levels: ['A'] } })
  expectRates(25, 50)
  for (const [group, start] of [[summary, '2026-12-10'], [categories, '2026-12-01']] as const) {
    await group.get('[role="button"][aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    expect(document.querySelector('[role="dialog"] table')?.textContent).toContain(start + ' ～ 2026-12-19')
    await click('button', '关闭')
  }
  await click('section[aria-label="设备资料专业汇总"] button', '重置')
  expectRates(12.5, 50)
  expect(categories.get('dl').text()).toContain('50.00%')
  await click('section[aria-label="各项目分类对比"] button', '重置')
  expectRates(12.5, 12.5)
})

test('专业单项目图按项目 ID 取五类资料，切换项目复用区间数据，查询和重置不改变上方汇总', async ({ onTestFinished }) => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/pdm-statistics', name: 'pdm-statistics', component: PdmSelectionReport },
  ] })
  await router.push({ name: 'pdm-statistics' })
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-18T16:30:00Z'))
  const projects = [{ value: 'p0', label: '无资料' }, { value: 'p1', label: '海岳' }, { value: 'p2', label: '云帆' }]
  const equipment = { projects, professions: [{ label: '内装', value: 'f1' }] }
  const selection = pdmSelection({ profession: '内装', type: '设备资料' }, { equipment, drawing: undefined })!
  const requests: { start_date: string }[] = []
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (String(url).includes('/options')) return Response.json({ success: true, data: equipment })
    const body = JSON.parse(String(init.body))
    requests.push(body)
    const source = report.tables[0]
    const rows = source.rows.filter(row => row.subtotal).flatMap(row => [
      ...projects.slice(1).map(item => ({ ...row, group_id: item.value, group_name: item.label, subtotal: false,
        total: 4, completed: 3, on_time: item.value === 'p1' ? 1 : 2, total_rate: 75, on_time_rate: item.value === 'p1' ? 25 : 50 })),
      row,
    ])
    return Response.json({ success: true, data: { ...report, tables: [{ ...source, rows }], start_date: body.start_date } })
  })
  const wrapper = mount(PdmSelectionReport, { attachTo: document.body, props: { ...selection, projects },
    global: { plugins: [router, createPinia()] } })
  await flushPromises()
  const single = wrapper.get('section[aria-label="单项目统计"]')
  const option = () => single.getComponent(ReportChart).props('option')
  expect(single.findAll('label').map(label => label.text())).toEqual(['开始时间', '结束时间', '项目'])
  expect(option()).toMatchObject({ series: [{ data: [25, 25, 25, 25, 25] }, { data: [75, 75, 75, 75, 75] }] })
  await single.get('[aria-label="设备资料项目"]').trigger('click')
  await flushPromises()
  Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(el => el.textContent?.includes('云帆'))!.click()
  await flushPromises()
  expect(single.get('[aria-label="设备资料项目"]').attributes('title')).toBe('云帆')
  expect(single.get('header').text()).toContain('海岳')
  await single.get('form').trigger('submit')
  await flushPromises()
  expect(requests).toHaveLength(1)
  expect(option()).toMatchObject({ series: [{ data: [50, 50, 50, 50, 50] }, { data: [75, 75, 75, 75, 75] }] })
  await single.get('[aria-label="开始时间"]').trigger('click')
  await flushPromises()
  Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '10')!.click()
  await flushPromises()
  await single.get('form').trigger('submit')
  await flushPromises()
  expect(requests[1]).toMatchObject({ start_date: '2026-12-10', equipment: { professions: ['f1'] } })
  expect(wrapper.get('[aria-label="按资料类型统计"] [aria-label="开始时间"]').text()).toContain('2026年12月01日')
  await single.get('[aria-haspopup="dialog"][role="button"]').trigger('click')
  await flushPromises()
  expect(document.querySelector('[role="dialog"] table')?.textContent).toContain('内装 · 云帆')
  expect(document.querySelector('[role="dialog"] table')?.textContent).toContain('2026-12-10 ～ 2026-12-19')
  expect(Array.from(document.querySelectorAll('tfoot tr > *'), cell => cell.textContent)).toEqual(['总计', '20', '15', '10', '50.00%', '75.00%'])
  Array.from(document.querySelectorAll('button')).find(el => el.textContent?.trim() === '关闭')!.click()
  await flushPromises()
  await single.findAll('button').find(button => button.text() === '重置')!.trigger('click')
  await flushPromises()
  expect(single.get('header').text()).toContain('海岳')
  expect(single.get('header').text()).toContain('2026-12-01')
})
