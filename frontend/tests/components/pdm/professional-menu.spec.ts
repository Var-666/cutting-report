// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import { createPinia } from 'pinia'
import { queryClient } from '@/api/queryClient'
import PdmStatisticsView from '@/views/PdmStatisticsView.vue'
import { h } from 'vue'
import { SidebarProvider } from '@/components/ui/sidebar'
import PdmNavigation from '@/components/pdm/PdmNavigation.vue'

enableAutoUnmount(afterEach)

async function navigation(query: Record<string, string | string[]> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmStatisticsView }],
  })
  await router.push({ name: 'pdm-statistics', query })
  const wrapper = mount(SidebarProvider, {
    attachTo: document.body,
    global: { plugins: [router] },
    slots: { default: () => h(PdmNavigation) },
  })
  const button = (name: string) => wrapper.findAll('button').find(item => item.text() === name)!
  const kinds = (name: string) => wrapper.findAll(`[aria-label="${name}资料类型"] a`)
  const current = () => wrapper.findAll('nav a[aria-current="page"]').map(link => link.text())
  return { router, wrapper, button, kinds, current }
}

test('总览默认收起专业，展开后展示八个专业，选择资料类型前保持原页面', async () => {
  const { router, wrapper, button, kinds, current } = await navigation()
  expect(current()).toEqual(['CSS资料总览'])
  expect(button('专业').attributes('aria-expanded')).toBe('false')
  await button('专业').trigger('click')
  expect(wrapper.findAll('[aria-label="专业"] button').map(item => item.text()))
    .toEqual(['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法'])
  await button('船体').trigger('click')
  expect(kinds('船体').map(item => item.text())).toEqual(['设备资料', '详设图纸'])
  await button('工法').trigger('click')
  expect(button('船体').attributes('aria-expanded')).toBe('false')
  expect(router.currentRoute.value.query).toEqual({})
  await kinds('工法')[1]!.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '工法', type: '详设图纸' })
  expect(current()).toEqual(['详设图纸'])
  await kinds('工法')[0]!.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '工法', type: '设备资料' })
  expect(current()).toEqual(['设备资料'])
  await wrapper.get('nav a').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({})
  expect(current()).toEqual(['CSS资料总览'])
  expect(button('专业').attributes('aria-expanded')).toBe('false')
})

test('深链接展开对应专业，Esc 收起并返回焦点，专业组收起时仍能进入项目', async () => {
  const { router, button, kinds, current } = await navigation({ profession: '内装', type: '设备资料' })
  expect(button('内装').attributes('aria-expanded')).toBe('true')
  expect(current()).toEqual(['设备资料'])
  await kinds('内装')[0]!.trigger('keydown', { key: 'Escape' })
  expect(document.activeElement).toBe(button('内装').element)
  expect(button('内装').attributes('aria-expanded')).toBe('false')
  await button('专业').trigger('click')
  expect(button('专业').attributes('aria-expanded')).toBe('false')
  await button('项目').trigger('click')
  await kinds('项目')[0]!.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ project: '', type: '设备资料' })
  expect(button('专业').attributes('aria-expanded')).toBe('false')
  router.back()
  await flushPromises()
  expect(button('专业').attributes('aria-expanded')).toBe('true')
  expect(button('内装').attributes('aria-expanded')).toBe('true')
  expect(button('项目').attributes('aria-expanded')).toBe('false')
})

test('按项目切换资料保留多选，切换专业或再次点击可收起子目录', async () => {
  const { router, button, kinds, current } = await navigation({ project: ['p1', 'p2'], type: '详设图纸' })
  expect(current()).toEqual(['详设图纸'])
  await kinds('项目')[0]!.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ project: ['p1', 'p2'], type: '设备资料' })
  expect(current()).toEqual(['设备资料'])
  await button('专业').trigger('click')
  await button('电气').trigger('click')
  expect(button('项目').attributes('aria-expanded')).toBe('false')
  expect(button('电气').attributes('aria-expanded')).toBe('true')
  await button('电气').trigger('click')
  expect(button('电气').attributes('aria-expanded')).toBe('false')
})

test('按专业默认总体，目录只有模板外专业时仍保留八项且不请求全部资料', async ({ onTestFinished }) => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmStatisticsView }],
  })
  await router.push({ name: 'pdm-statistics', query: { profession: '', type: '设备资料' } })
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
    Response.json({ success: true, data: { projects: [], professions: [{ value: 'm1', label: '机管' }] } }))
  onTestFinished(() => {
    fetch.mockRestore()
    queryClient.clear()
  })
  const view = mount(PdmStatisticsView, { global: { plugins: [router, createPinia()] } })
  await flushPromises()
  expect(router.currentRoute.value.query.profession).toBe('总体')
  expect(view.text()).toContain('当前项目或专业没有对应资料')
  expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/v1/pdm-statistics/options', '/api/v1/pdm-statistics/options'])
})

test('项目弹窗搜索全部项目时保留已选标签，确认关闭后保留自动保存的选择', async ({ onTestFinished }) => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmStatisticsView }],
  })
  await router.push({ name: 'pdm-statistics', query: { profession: '总体', type: '设备资料' } })
  const projects = [
    { value: 'a', label: '海岳 · H2601' }, { value: 'b', label: '云帆 · H2602' }, { value: 'c', label: '远星 · H2603' },
  ]
  const writes: string[][] = []
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (String(url).includes('/project-preference')) {
      if (init.method === 'PUT') writes.push(JSON.parse(String(init.body)).projects)
      return ok({ projects: writes.at(-1) ?? ['c'] })
    }
    const body = JSON.parse(String(init.body))
    if (String(url).includes('/options')) return ok({
      projects: body.kind === 'equipment' ? projects.slice(0, 2) : projects.slice(1),
      professions: [{ value: 'f1', label: '总体' }],
    })
    return ok({ group_by: body.group_by, tables: [], summaries: {} })
  })
  onTestFinished(() => { queryClient.clear(); vi.unstubAllGlobals() })
  const wrapper = mount(SidebarProvider, {
    attachTo: document.body, global: { plugins: [router, createPinia()] },
    slots: { default: () => [h(PdmNavigation), h(PdmStatisticsView)] },
  })
  await flushPromises()
  const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')
  const open = async (index: number) => {
    await wrapper.findAll('[aria-label="项目资料类型"] a')[index].trigger('click')
    await flushPromises()
    expect(dialog()?.textContent).toContain('选择项目')
  }
  const close = async () => {
    dialog()!.querySelector<HTMLButtonElement>('[data-slot="dialog-close"]')!.click()
    await flushPromises()
    expect(dialog()).toBeNull()
  }
  const action = async (name: string) => {
    Array.from(dialog()!.querySelectorAll('button')).find(button => button.textContent?.trim() === name)!.click()
    await flushPromises()
  }
  const entries = () => Array.from(dialog()!.querySelectorAll<HTMLButtonElement>('[aria-label="已选项目"] button'))
  const badges = () => entries().map(item => item.textContent?.trim())
  const matches = () => Array.from(dialog()!.querySelectorAll<HTMLButtonElement>('ul[aria-label="搜索结果"] li button'))
  const results = () => matches().map(item => [item.textContent?.trim(), item.getAttribute('aria-pressed')])
  expect(dialog()).toBeNull()
  await wrapper.findAll('nav button').find(button => button.text() === '项目')!.trigger('click')
  await open(0)
  expect(badges()).toEqual(['远星 · H2603'])
  expect(results()).toEqual([])
  expect(dialog()?.textContent).not.toContain('查看全部项目')
  expect(writes).toEqual([])
  const search = dialog()!.querySelector<HTMLInputElement>('input[type="search"]')!
  async function filter(value: string) {
    search.value = value
    search.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
  }
  await filter('h2602')
  expect(results()).toEqual([['云帆 · H2602', 'false']])
  expect(badges()).toEqual(['远星 · H2603'])
  matches()[0].click()
  await flushPromises()
  expect(writes).toEqual([['c', 'b']])
  expect(results()).toEqual([['云帆 · H2602', 'true']])
  expect(badges()).toEqual(['云帆 · H2602', '远星 · H2603'])
  await filter('未匹配')
  expect(dialog()?.textContent).toContain('没有匹配的项目')
  expect(badges()).toEqual(['云帆 · H2602', '远星 · H2603'])
  await filter('远星')
  expect(results()).toEqual([['远星 · H2603', 'true']])
  await filter('H26')
  expect(results()).toEqual([['云帆 · H2602', 'true'], ['远星 · H2603', 'true'], ['海岳 · H2601', 'false']])
  await filter('')
  expect(results()).toEqual([])
  expect(badges()).toEqual(['云帆 · H2602', '远星 · H2603'])
  await action('确认')
  expect(dialog()).toBeNull()
  expect(writes).toEqual([['c', 'b']])
  expect(wrapper.findAll('[aria-label="对比项目"] li').map(el => el.text())).toEqual(['云帆 · H2602', '远星 · H2603'])
  await open(0)
  expect(badges()).toEqual(['云帆 · H2602', '远星 · H2603'])
  await close()
  await open(1)
  expect(router.currentRoute.value.query.type).toBe('详设图纸')
  expect(badges()).toEqual(['云帆 · H2602', '远星 · H2603'])
  entries()[0].click()
  await flushPromises()
  expect(writes).toEqual([['c', 'b'], ['c']])
  expect(badges()).toEqual(['远星 · H2603'])
  await action('清空选择')
  expect(badges()).toEqual([])
  expect(dialog()?.textContent).toContain('当前统计全部项目')
  expect(results()).toEqual([])
  expect(writes).toEqual([['c', 'b'], ['c'], []])
  await close()
  await wrapper.findAll('nav button').find(button => button.text() === '总体')!.trigger('click')
  await wrapper.get('[aria-label="总体资料类型"] a').trigger('click')
  await flushPromises()
  expect(dialog()).toBeNull()
})
