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

test('左右日历独立翻月互不联动，且同月不铺区间色带、跨月才显示', async () => {
  const wrapper = mount(DualDateRangePicker, { props: baseProps, attachTo: document.body })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')

  const titles = () => wrapper.findAll('button[data-slot="drp-title"]').map(el => el.text())
  expect(titles()).toEqual(['2026年12月', '2026年12月'])
  expect(wrapper.findAll('.drp-day.in-range')).toHaveLength(0)

  await wrapper.get('button[aria-label="开始日期上个月"]').trigger('click')
  expect(titles()).toEqual(['2026年11月', '2026年12月'])
  expect(wrapper.findAll('.drp-day.in-range').length).toBeGreaterThan(0)

  await wrapper.get('button[aria-label="结束日期上个月"]').trigger('click')
  expect(titles()).toEqual(['2026年11月', '2026年11月'])
  expect(wrapper.findAll('.drp-day.in-range')).toHaveLength(0)
})

test('结束早于开始时不覆盖另一侧，提示错误并支持一键对调', async () => {
  const wrapper = mount(DualDateRangePicker, {
    props: { startDate: '2026-12-10', endDate: '2026-12-22', anchorDate: '2026-12-22' },
    attachTo: document.body,
  })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')

  const panes = wrapper.findAll('.drp-pane')
  await panes[1].get('button[data-iso="2026-12-05"]').trigger('click')

  expect((wrapper.get('input[aria-label="开始日期输入"]').element as HTMLInputElement).value).toBe('2026-12-10')
  expect((wrapper.get('input[aria-label="结束日期输入"]').element as HTMLInputElement).value).toBe('2026-12-05')
  expect(wrapper.get('.drp-summary').text()).toContain('结束日期不能早于开始日期')
  expect(wrapper.get('button[data-slot="drp-apply"]').attributes('disabled')).toBeDefined()

  await wrapper.get('button[data-slot="drp-swap"]').trigger('click')
  expect(wrapper.get('button[data-slot="drp-apply"]').attributes('disabled')).toBeUndefined()
  await wrapper.get('button[data-slot="drp-apply"]').trigger('click')
  expect(wrapper.emitted('apply')).toEqual([[
    { startDate: '2026-12-05', endDate: '2026-12-10', preset: 'custom' },
  ]])
})

test('支持今天和昨天快捷区间，且应用前不修改外部筛选条件', async () => {
  const wrapper = mount(DualDateRangePicker, { props: baseProps, attachTo: document.body })
  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')

  const preset = (text: string) => wrapper.findAll('button[data-slot="drp-preset"]').find(b => b.text() === text)!
  await preset('昨天').trigger('click')
  expect(wrapper.emitted('apply')).toBeUndefined()
  await wrapper.get('button[data-slot="drp-apply"]').trigger('click')
  expect(wrapper.emitted('apply')).toEqual([[
    { startDate: '2026-12-21', endDate: '2026-12-21', preset: 'yesterday' },
  ]])

  await wrapper.get('button[data-slot="drp-trigger"]').trigger('click')
  await preset('今天').trigger('click')
  await wrapper.get('button[data-slot="drp-apply"]').trigger('click')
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
  expect(wrapper.get('.drp-summary').text()).toContain('超过单次查询上限 7 天')
  expect(wrapper.get('button[data-slot="drp-apply"]').attributes('disabled')).toBeDefined()
})
