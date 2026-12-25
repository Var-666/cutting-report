// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'

enableAutoUnmount(afterEach)

const baseProps = {
  startDate: '2026-12-01',
  endDate: '2026-12-22',
  anchorDate: '2026-12-22',
}

function dialog() {
  const el = document.body.querySelector<HTMLElement>('.drp-pop')
  if (!el) throw new Error('Expected .drp-pop dialog to be mounted in body')
  return el
}

function click(el: Element | null) {
  if (!(el instanceof HTMLElement)) throw new Error('Expected clickable element')
  el.click()
}

test('左右日历独立翻月互不联动，且同月不铺区间色带、跨月才显示', async () => {
  const wrapper = mount(DualDateRangePicker, { props: baseProps, attachTo: document.body })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')
  await flushPromises()

  const titles = () => Array.from(dialog().querySelectorAll('button[data-slot="drp-title"]')).map(el => el.textContent?.trim())
  expect(titles()).toEqual(['2026年12月', '2026年12月'])
  expect(dialog().querySelectorAll('.drp-day.in-range')).toHaveLength(0)

  click(dialog().querySelector('button[aria-label="开始日期上个月"]'))
  await wrapper.vm.$nextTick()
  expect(titles()).toEqual(['2026年11月', '2026年12月'])
  expect(dialog().querySelectorAll('.drp-day.in-range').length).toBeGreaterThan(0)

  click(dialog().querySelector('button[aria-label="结束日期上个月"]'))
  await wrapper.vm.$nextTick()
  expect(titles()).toEqual(['2026年11月', '2026年11月'])
  expect(dialog().querySelectorAll('.drp-day.in-range')).toHaveLength(0)
})

test('结束早于开始时不覆盖另一侧，提示错误并支持一键对调', async () => {
  const wrapper = mount(DualDateRangePicker, {
    props: { startDate: '2026-12-10', endDate: '2026-12-22', anchorDate: '2026-12-22' },
    attachTo: document.body,
  })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')
  await flushPromises()

  const panes = dialog().querySelectorAll('.drp-pane')
  click(panes[1].querySelector('button[data-iso="2026-12-05"]'))
  await wrapper.vm.$nextTick()

  expect((dialog().querySelector('input[aria-label="开始日期输入"]') as HTMLInputElement).value).toBe('2026-12-10')
  expect((dialog().querySelector('input[aria-label="结束日期输入"]') as HTMLInputElement).value).toBe('2026-12-05')
  expect(dialog().querySelector('.drp-summary')?.textContent).toContain('结束日期不能早于开始日期')
  expect(dialog().querySelector('button[data-slot="drp-apply"]')?.hasAttribute('disabled')).toBe(true)

  click(dialog().querySelector('button[data-slot="drp-swap"]'))
  await wrapper.vm.$nextTick()
  expect(dialog().querySelector('button[data-slot="drp-apply"]')?.hasAttribute('disabled')).toBe(false)
  click(dialog().querySelector('button[data-slot="drp-apply"]'))
  await wrapper.vm.$nextTick()
  expect(wrapper.emitted('apply')).toEqual([[
    { startDate: '2026-12-05', endDate: '2026-12-10', preset: 'custom' },
  ]])
})

test('支持今天和昨天快捷区间，且应用前不修改外部筛选条件', async () => {
  const wrapper = mount(DualDateRangePicker, { props: baseProps, attachTo: document.body })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')
  await flushPromises()

  const preset = (text: string) => Array.from(dialog().querySelectorAll('button[data-slot="drp-preset"]')).find(b => b.textContent?.trim() === text)!
  click(preset('昨天'))
  await wrapper.vm.$nextTick()
  expect(wrapper.emitted('apply')).toBeUndefined()
  click(dialog().querySelector('button[data-slot="drp-apply"]'))
  await wrapper.vm.$nextTick()
  expect(wrapper.emitted('apply')).toEqual([[
    { startDate: '2026-12-21', endDate: '2026-12-21', preset: 'yesterday' },
  ]])

  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')
  await flushPromises()
  click(preset('今天'))
  await wrapper.vm.$nextTick()
  click(dialog().querySelector('button[data-slot="drp-apply"]'))
  await wrapper.vm.$nextTick()
  expect(wrapper.emitted('apply')?.[1]).toEqual([
    { startDate: '2026-12-22', endDate: '2026-12-22', preset: 'today' },
  ])
})

test('超过最大天数上限时禁用应用并保留草稿提示', async () => {
  const wrapper = mount(DualDateRangePicker, {
    props: { startDate: '2026-12-01', endDate: '2026-12-10', anchorDate: '2026-12-22', maxDays: 7 },
    attachTo: document.body,
  })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')
  await flushPromises()
  expect(dialog().querySelector('.drp-summary')?.textContent).toContain('超过单次查询上限 7 天')
  expect(dialog().querySelector('button[data-slot="drp-apply"]')?.hasAttribute('disabled')).toBe(true)
})

test('月初重复匹配时保留快捷区间的提交顺序，应用后焦点回到入口', async () => {
  const wrapper = mount(DualDateRangePicker, {
    props: { ...baseProps, anchorDate: '2026-12-01' }, attachTo: document.body,
  })
  const trigger = wrapper.get('button[aria-label="选择报表统计区间"]')
  await trigger.trigger('click')
  await flushPromises()
  const choices = () => Array.from(dialog().querySelectorAll('button[aria-pressed="true"]')).map(b => b.textContent?.trim())
  click(Array.from(dialog().querySelectorAll('button')).find(b => b.textContent?.trim() === '本月至今')!)
  await wrapper.vm.$nextTick()
  expect(choices()).toEqual(['今天', '本月至今'])
  click(dialog().querySelector('button[data-slot="drp-apply"]'))
  await wrapper.vm.$nextTick()
  expect(wrapper.emitted('apply')).toEqual([[{ startDate: '2026-12-01', endDate: '2026-12-01', preset: 'today' }]])
  expect(document.activeElement).toBe(trigger.element)
})

test('手填无效日期不能应用，修正后按回车只更新草稿，取消后恢复原值', async () => {
  const wrapper = mount(DualDateRangePicker, { props: baseProps, attachTo: document.body })
  const trigger = wrapper.get('button[aria-label="选择报表统计区间"]')
  await trigger.trigger('click')
  await flushPromises()
  const start = () => dialog().querySelector<HTMLInputElement>('input[aria-label="开始日期输入"]')!
  const enter = async (value: string) => {
    start().value = value
    start().dispatchEvent(new Event('input', { bubbles: true }))
    await wrapper.vm.$nextTick()
    start().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await wrapper.vm.$nextTick()
  }
  await enter('2026-11-31')
  expect(dialog().querySelector<HTMLButtonElement>('[data-slot="drp-apply"]')!.disabled).toBe(true)
  await enter('2026-11-30')
  expect(dialog().querySelector<HTMLButtonElement>('[data-slot="drp-apply"]')!.disabled).toBe(false)
  expect(dialog().querySelector('.drp-summary')?.textContent).toContain('2026-11-30')
  click(dialog().querySelector('button[data-slot="drp-cancel"]'))
  await wrapper.vm.$nextTick()
  expect(wrapper.emitted('apply')).toBeUndefined()
  await trigger.trigger('click')
  await flushPromises()
  expect(start().value).toBe(baseProps.startDate)
})

test('键盘选中相邻月份的结束日只移动右侧，Esc 关闭后保留已应用区间', async () => {
  const wrapper = mount(DualDateRangePicker, {
    props: { startDate: '2026-08-18', endDate: '2026-08-18' }, attachTo: document.body,
  })
  const trigger = wrapper.get('button[aria-label="选择报表统计区间"]')
  await trigger.trigger('click')
  await flushPromises()
  const [left, right] = dialog().querySelectorAll<HTMLElement>('.drp-pane')
  click(left.querySelector('button[aria-label="2026-08-30"]'))
  await wrapper.vm.$nextTick()
  const day = right.querySelector<HTMLButtonElement>('button[aria-label="2026-09-01"]')!
  day.focus()
  day.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  await flushPromises()
  expect(left.querySelector('.drp-role-val')?.textContent).toBe('2026-08-30')
  expect(right.querySelector('.drp-role-val')?.textContent).toBe('2026-09-01')
  expect(right.querySelector('.drp-title-btn')?.textContent).toContain('2026年09月')
  expect(dialog().querySelector('.drp-summary')?.textContent).toContain('共 3 天')
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  await flushPromises()
  expect(trigger.attributes('aria-expanded')).toBe('false')
  expect(document.activeElement).toBe(trigger.element)
  expect(wrapper.emitted('apply')).toBeUndefined()
  expect(wrapper.emitted('update:startDate')).toBeUndefined()
  expect(wrapper.emitted('update:endDate')).toBeUndefined()
})

test('手输结束日按首尾两天计算闰月区间，超限可修正且只有应用才提交', async () => {
  const wrapper = mount(DualDateRangePicker, {
    props: { startDate: '2024-02-28', endDate: '2024-02-28', maxDays: 3 }, attachTo: document.body,
  })
  await wrapper.get('button[aria-label="选择报表统计区间"]').trigger('click')
  await flushPromises()
  const end = dialog().querySelector<HTMLInputElement>('input[aria-label="结束日期输入"]')!
  const apply = dialog().querySelector<HTMLButtonElement>('[data-slot="drp-apply"]')!
  async function fill(value: string) {
    end.focus()
    end.value = value
    end.dispatchEvent(new Event('input', { bubbles: true }))
    await wrapper.vm.$nextTick()
    end.blur()
    await flushPromises()
  }
  await fill('2024-03-02')
  expect(apply.disabled).toBe(true)
  expect(dialog().querySelector('.drp-summary')?.textContent).toContain('当前 4 天')
  await fill('2024-03-01')
  expect(apply.disabled).toBe(false)
  expect(wrapper.emitted('update:endDate')).toBeUndefined()
  click(apply)
  expect(wrapper.emitted('apply')).toEqual([[
    { startDate: '2024-02-28', endDate: '2024-03-01', preset: 'custom' },
  ]])
})
