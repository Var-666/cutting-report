// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { h } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'
import { SidebarProvider } from '@/components/ui/sidebar'
import SidebarLinesSection from '@/layouts/modules/SidebarLinesSection.vue'
import type { ProductionLine } from '@/types/devices'

const enterLine = vi.fn(async () => undefined)
vi.mock('@/composables/useDeviceSelection', () => ({
  useDeviceSelection: () => ({ enterLine }),
}))

enableAutoUnmount(afterEach)
afterEach(() => { enterLine.mockClear() })

function makeLines(count: number): ProductionLine[] {
  return Array.from({ length: count }, (_, i) => {
    const type = i % 3 === 0 ? 'cutting' : i % 3 === 1 ? 'welding' : 'profile_cutting'
    const type_name = type === 'cutting' ? '激光切割' : type === 'welding' ? '焊接' : '型材切割'
    return {
      id: `line-${i + 1}`,
      name: `${type_name}-${i + 1}#`,
      type,
      type_name,
      enabled: i !== count - 1,
      home_path: '/admin/cutting/home',
    } as ProductionLine
  })
}

function mountSection(lines: ProductionLine[], activeKey = 'line:line-1') {
  return mount(SidebarProvider, {
    attachTo: document.body,
    slots: { default: () => h(SidebarLinesSection, { lines, activeKey }) },
  })
}

test('不超过 6 条产线时全部平铺并标注未接入状态', async () => {
  const wrapper = mountSection(makeLines(5))
  expect(wrapper.findAll('button[data-sidebar="menu-button"]')).toHaveLength(5)
  expect(wrapper.text()).toContain('未接入')
  expect(wrapper.find('[data-slot="all-lines-trigger"]').exists()).toBe(false)
  await wrapper.findAll('button[data-sidebar="menu-button"]')[1].trigger('click')
  expect(enterLine).toHaveBeenCalledWith('line-2')
})

test('7 到 15 条产线时按工艺折叠且默认仅展开当前所在组', () => {
  const wrapper = mountSection(makeLines(12), 'line:line-2')
  const triggers = wrapper.findAll('[data-slot="line-group-trigger"]')
  expect(triggers).toHaveLength(3)
  expect(triggers[0].attributes('aria-expanded')).toBe('false')
  expect(triggers[1].attributes('aria-expanded')).toBe('true')
  expect(triggers[2].attributes('aria-expanded')).toBe('false')
})

test('超过 15 条产线时展示精简常用列表和可搜索的全部产线弹窗', async () => {
  const wrapper = mountSection(makeLines(20), 'line:line-1')
  expect(wrapper.findAll('button[data-sidebar="menu-button"]')).toHaveLength(5)
  const trigger = wrapper.get('[data-slot="all-lines-trigger"]')
  expect(trigger.text()).toContain('全部产线')
  expect(trigger.text()).toContain('20')
  await trigger.trigger('click')
  await flushPromises()
  const search = document.querySelector<HTMLInputElement>('input[aria-label="搜索产线名称"]')!
  search.value = '焊接-17'
  search.dispatchEvent(new Event('input'))
  await flushPromises()
  const items = document.querySelectorAll<HTMLButtonElement>('[data-slot="all-lines-item"]')
  expect(items).toHaveLength(1)
  items[0].click()
  await flushPromises()
  expect(enterLine).toHaveBeenCalledWith('line-17')
})
