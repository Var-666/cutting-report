// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, test } from 'vitest'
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
    props: { professions, loading: false, error: '' },
  })
  return { router, wrapper }
}

test('总览页不渲染二级筛选行', async () => {
  const { wrapper } = await mountTabs(['船体', '轮机'])
  expect(wrapper.find('[aria-label="选择专业"]').exists()).toBe(false)
  expect(wrapper.find('nav').exists()).toBe(false)
})

test('专业少于等于 6 个时用轻量药丸平铺，切换资料类型保留当前专业', async () => {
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

test('专业超过 6 个时自动收为带搜索的下拉选择器', async () => {
  const profs = ['船体', '轮机', '电气', '舾装', '管系', '涂装', '内装']
  const { router, wrapper } = await mountTabs(profs, { profession: '船体', type: '设备资料' })
  const trigger = wrapper.get('button[aria-label="选择专业"]')
  expect(trigger.text()).toContain('船体')
  expect(wrapper.text()).toContain('共 7 个专业')
  await trigger.trigger('click')
  await flushPromises()
  const search = document.querySelector<HTMLInputElement>('input[aria-label="搜索专业"]')!
  search.value = '涂'
  search.dispatchEvent(new Event('input'))
  await flushPromises()
  const matches = document.querySelectorAll<HTMLAnchorElement>('[aria-label="专业列表"] a')
  expect(Array.from(matches, el => el.textContent?.trim())).toEqual(['涂装'])
  matches[0].click()
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '涂装', type: '设备资料' })
})

test('按项目视图保留多选项目 query，切换资料类型不丢失', async () => {
  const { router, wrapper } = await mountTabs(['船体'], { project: ['p1', 'p2'], type: '详设图纸' })
  const kinds = wrapper.get('nav[aria-label="项目资料类型"]').findAll('a')
  expect(kinds[1].attributes('aria-current')).toBe('page')
  await kinds[0].trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ project: ['p1', 'p2'], type: '设备资料' })
})

test('无可用专业时展示暂无专业提示，不渲染无效药丸', async () => {
  const { wrapper } = await mountTabs([], { profession: '', type: '设备资料' })
  expect(wrapper.text()).toContain('暂无专业')
  expect(wrapper.get('[aria-label="选择专业"]').findAll('a')).toHaveLength(0)
})
