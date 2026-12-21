// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import ReportPeriodPicker from '@/components/reports/ReportPeriodPicker.vue'

enableAutoUnmount(afterEach)

async function selectButton(label: string) {
  await flushPromises()
  const buttons = document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')
  const button = Array.from(buttons).find(item => item.textContent?.trim() === label)
  if (!button) throw new Error(`找不到区间操作 ${label}`)
  button.click()
  await flushPromises()
}

const props = { startDate: '2024-03-01', endDate: '2024-03-02' }

test('上月按完整闰月取值，点击应用前保留原查询条件', async () => {
  const picker = mount(ReportPeriodPicker, { props, attachTo: document.body })
  await picker.get('button[aria-haspopup="dialog"]').trigger('click')
  await selectButton('上月')
  expect(picker.emitted('update:startDate')).toBeUndefined()
  expect(picker.emitted('update:endDate')).toBeUndefined()
  expect(picker.emitted('apply')).toBeUndefined()

  await selectButton('应用')
  expect(picker.emitted('update:startDate')).toEqual([['2024-02-01']])
  expect(picker.emitted('update:endDate')).toEqual([['2024-02-29']])
  expect(picker.emitted('apply')).toEqual([[
    { startDate: '2024-02-01', endDate: '2024-02-29', preset: 'previous_month' },
  ]])
})

test('首尾两天均计入上限，超限后仍能改选有效区间', async () => {
  const picker = mount(ReportPeriodPicker, { props: { ...props, startDate: '2024-02-24', maxDays: 7 }, attachTo: document.body })
  await picker.get('button[aria-haspopup="dialog"]').trigger('click')
  await selectButton('应用')
  expect(picker.emitted('apply')).toBeUndefined()
  expect(picker.emitted('validation-error')).toEqual([['查询区间最长为 7 天']])

  await selectButton('最近 7 天')
  await selectButton('应用')
  expect(picker.emitted('apply')).toEqual([[
    { startDate: '2024-02-25', endDate: '2024-03-02', preset: 'last7' },
  ]])
})

test('关闭区间选择丢弃未应用的草稿并返回触发按钮', async () => {
  const picker = mount(ReportPeriodPicker, { props, attachTo: document.body })
  const trigger = picker.get('button[aria-haspopup="dialog"]')
  await trigger.trigger('click')
  await selectButton('上月')
  const close = document.querySelector<HTMLButtonElement>('button[aria-label="关闭区间选择"]')
  expect(close).not.toBeNull()
  close!.click()
  await flushPromises()
  expect(trigger.attributes('aria-expanded')).toBe('false')
  expect(document.activeElement).toBe(trigger.element)
  expect(picker.emitted('apply')).toBeUndefined()
  expect(picker.emitted('update:startDate')).toBeUndefined()
  expect(picker.emitted('update:endDate')).toBeUndefined()
})

test('自定义单日可直接应用，未提交的选区不会改变原查询', async () => {
  const picker = mount(ReportPeriodPicker, { props, attachTo: document.body })
  await picker.get('button[aria-haspopup="dialog"]').trigger('click')
  await flushPromises()
  const day = document.querySelector<HTMLButtonElement>('button[data-value="2024-03-12"]')
  expect(day?.closest('[aria-disabled="true"]')).toBeNull()
  day!.click()
  await flushPromises()
  expect(picker.emitted('update:startDate')).toBeUndefined()
  await selectButton('应用')
  expect(picker.emitted('apply')).toEqual([[
    { startDate: '2024-03-12', endDate: '2024-03-12', preset: 'custom' },
  ]])
})
