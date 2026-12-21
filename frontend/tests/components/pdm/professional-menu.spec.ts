// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import { SidebarProvider } from '@/components/ui/sidebar'
import PdmNavigation from '@/components/pdm/PdmNavigation.vue'

enableAutoUnmount(afterEach)
afterEach(() => { vi.useRealTimers() })

async function navigation() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ name: 'pdm-statistics', path: '/admin/pdm-statistics', component: PdmNavigation }],
  })
  await router.push({ name: 'pdm-statistics' })
  const wrapper = mount(SidebarProvider, {
    attachTo: document.body,
    global: { plugins: [router] },
    slots: { default: () => h(PdmNavigation, { professions: ['船体', '轮机'], loading: false, error: '' }) },
  })
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const [group, ...buttons] = wrapper.findAll('button[aria-expanded]')
  return { router, wrapper, group, buttons }
}

async function advance(ms: number) {
  await vi.advanceTimersByTimeAsync(ms)
  await flushPromises()
}

test('悬停不打开专业，点击才打开，移开指针保持打开，再点收起', async () => {
  const { buttons: [first, next] } = await navigation()
  const mouse = { pointerType: 'mouse' }
  await first.trigger('pointerenter', mouse)
  await advance(300)
  expect(first.attributes('aria-expanded')).toBe('false')
  await first.trigger('click')
  expect(first.attributes('aria-expanded')).toBe('true')
  await first.trigger('pointerleave', mouse)
  await next.trigger('pointerenter', mouse)
  await advance(300)
  expect(first.attributes('aria-expanded')).toBe('true')
  expect(next.attributes('aria-expanded')).toBe('false')
  await first.trigger('click')
  expect(first.attributes('aria-expanded')).toBe('false')
})

test('切换专业后仅保留新菜单，选择资料后保持展开并高亮对应统计', async () => {
  const { router, buttons: [first, next] } = await navigation()
  await first.trigger('click')
  await next.trigger('click')
  await advance(200)
  expect(first.attributes('aria-expanded')).toBe('false')
  expect(next.attributes('aria-expanded')).toBe('true')
  const links = document.querySelectorAll<HTMLAnchorElement>('[aria-label="轮机资料类型"] a')
  expect(Array.from(links, link => link.textContent?.trim())).toEqual(['设备资料', '详设图纸'])
  links[1].click()
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '轮机', type: '详设图纸' })
  await advance(200)
  document.body.click()
  await flushPromises()
  expect(next.attributes('aria-expanded')).toBe('true')
  const current = document.querySelectorAll('[aria-label="轮机资料类型"] a[aria-current="page"]')
  expect(current).toHaveLength(1)
  expect(current[0].textContent?.trim()).toBe('详设图纸')
  document.querySelector<HTMLAnchorElement>('[aria-label="轮机资料类型"] a')!.click()
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ profession: '轮机', type: '设备资料' })
  expect(next.attributes('aria-expanded')).toBe('true')
  expect(links[0].getAttribute('aria-current')).toBe('page')
})

test('项目菜单与专业互斥，默认进入全部项目，切换资料保留多选项目', async () => {
  const { router, buttons: [first, , project] } = await navigation()
  await first.trigger('click')
  await project.trigger('click')
  await advance(200)
  expect(first.attributes('aria-expanded')).toBe('false')
  const links = () => Array.from(document.querySelectorAll<HTMLAnchorElement>('[aria-label="项目资料类型"] a'))
  expect(links().map(link => link.textContent?.trim())).toEqual(['设备资料', '详设图纸'])
  links()[1].click()
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ project: '', type: '详设图纸' })
  expect(project.attributes('aria-expanded')).toBe('true')
  await router.push({ name: 'pdm-statistics', query: { project: ['p1', 'p2'], type: '详设图纸' } })
  await advance(200)
  expect(links().map(link => link.getAttribute('aria-current'))).toEqual([null, 'page'])
  links()[0].click()
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ project: ['p1', 'p2'], type: '设备资料' })
  expect(project.attributes('aria-expanded')).toBe('true')
})

test('专业分组和资料类型在侧栏内下拉，Esc 返回触发按钮，收起分组不隐藏项目', async () => {
  const { wrapper, group, buttons: [first, , project] } = await navigation()
  expect(group.text()).toBe('专业')
  expect(group.attributes('aria-expanded')).toBe('true')
  await first.trigger('click')
  const link = wrapper.get('[aria-label="专业"] [aria-label="船体资料类型"] a')
  expect(link.text()).toBe('设备资料')
  expect(document.querySelector('[role="dialog"]')).toBeNull()
  await link.trigger('keydown', { key: 'Escape' })
  expect(document.activeElement).toBe(first.element)
  expect(first.attributes('aria-expanded')).toBe('false')
  await first.trigger('click')
  await group.trigger('click')
  await advance(200)
  expect(group.attributes('aria-expanded')).toBe('false')
  expect(wrapper.find('[aria-label="专业"]').exists()).toBe(false)
  await project.trigger('click')
  expect(wrapper.findAll('[aria-label="项目资料类型"] a').map(item => item.text())).toEqual(['设备资料', '详设图纸'])
  await group.trigger('click')
  expect(project.attributes('aria-expanded')).toBe('true')
  expect(wrapper.get('[aria-label="专业"] button').attributes('aria-expanded')).toBe('false')
})
