// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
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
  expect(dialog().querySelector('.drp-summary')?.textContent).toContain('超过单次查询上限 7 天')
  expect(dialog().querySelector('button[data-slot="drp-apply"]')?.hasAttribute('disabled')).toBe(true)
})
