// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import { createPinia } from 'pinia'
import { queryClient } from '@/api/queryClient'
import PdmStatisticsView from '@/views/PdmStatisticsView.vue'
import PdmInlineTabs from '@/components/pdm/PdmInlineTabs.vue'

enableAutoUnmount(afterEach)

async function mountTabs(professions: string[], query: Record<string, string | string[]> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ name: 'pdm-statistics', path: '/admin/pdm-statistics', component: { template: '<div />' } }],
  })
  await router.push({ name: 'pdm-statistics', query })
  const wrapper = mount(PdmInlineTabs, {
    attachTo: document.body,
    global: { plugins: [router] },
    props: { professions, error: '' },
  })
  return { router, wrapper }
}

test('总览页不渲染二级筛选行', async () => {
  const { wrapper } = await mountTabs(['船体', '轮机'])
  expect(wrapper.find('[aria-label="选择专业"]').exists()).toBe(false)
  expect(wrapper.find('nav').exists()).toBe(false)
})

test('切换资料类型保留当前专业', async () => {
  const { router, wrapper } = await mountTabs(['船体', '轮机', '电气'], { profession: '船体', type: '设备资料' })
  const pills = wrapper.get('[aria-label="选择专业"]').findAll('a')
  expect(pills.map(a => a.text())).toEqual(['船体', '轮机', '电气'])
  await pills[1].trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '轮机', type: '设备资料' })
  const kinds = wrapper.get('nav[aria-label="轮机资料类型"]').findAll('a')
  expect(kinds.map(a => a.text())).toEqual(['设备资料', '详设图纸'])
  await kinds[1].trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '轮机', type: '详设图纸' })
  expect(kinds[1].attributes('aria-current')).toBe('page')
})

test('八个专业全部直接展示，单击即可切换专业并保留资料类型', async () => {
  const profs = ['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法']
  const { router, wrapper } = await mountTabs(profs, { profession: '内装', type: '详设图纸' })
  const group = wrapper.get('[aria-label="选择专业"]')
  const links = group.findAll('a')
  expect(links.map(link => link.text())).toEqual(profs)
  expect(group.get('[aria-current="page"]').text()).toBe('内装')
  await links[7].trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '工法', type: '详设图纸' })
  expect(group.findAll('[aria-current="page"]').map(link => link.text())).toEqual(['工法'])
})

test('按项目视图保留多选项目 query，切换资料类型不丢失', async () => {
  const { router, wrapper } = await mountTabs(['船体'], { project: ['p1', 'p2'], type: '详设图纸' })
  const kinds = wrapper.get('nav[aria-label="项目资料类型"]').findAll('a')
  expect(kinds[1].attributes('aria-current')).toBe('page')
  await kinds[0].trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ project: ['p1', 'p2'], type: '设备资料' })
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
  const group = view.get('[aria-label="选择专业"]')
  expect(group.findAll('a').map(a => a.text())).toEqual(['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法'])
  expect(group.get('[aria-current="page"]').text()).toBe('总体')
  expect(router.currentRoute.value.query.profession).toBe('总体')
  expect(view.text()).toContain('当前项目或专业没有对应资料')
  expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/v1/pdm-statistics/options', '/api/v1/pdm-statistics/options'])
})
