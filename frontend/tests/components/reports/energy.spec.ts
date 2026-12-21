// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import EnergyReading from '@/components/reports/EnergyReading.vue'

test('实测零耗量可用键盘核对读数，切换到缺测记录时不显示旧依据', async () => {
  const evidence = '起始 120.5 kWh，结束 120.5 kWh'
  const reading = mount(EnergyReading, {
    attachTo: document.body,
    props: { label: '耗电量', value: '0.00', evidence },
  })
  const button = reading.get('button')
  await button.trigger('click')
  await flushPromises()
  const id = button.attributes('aria-controls')
  if (!id) throw new Error("读数按钮未关联到依据弹窗")
  expect(document.getElementById(id)?.textContent).toBe(evidence)
  await button.trigger('keydown', { key: 'Escape' })
  expect(button.attributes('aria-expanded')).toBe('false')
  await reading.setProps({ value: '--', evidence: null })
  expect(reading.text()).toBe('--')
  expect(reading.find('button').exists()).toBe(false)
  expect(document.getElementById(id)).toBeNull()
  reading.unmount()
})
