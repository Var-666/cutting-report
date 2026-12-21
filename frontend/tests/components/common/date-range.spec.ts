// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import { defineComponent, ref } from 'vue'
import DateRangeField from '@/components/common/DateRangeField.vue'

test('空区间逐项输入保留起止值，清空两端恢复未选择', async () => {
  const range = ref<[string, string] | null>(null)
  const wrapper = mount(defineComponent({
    components: { DateRangeField },
    setup: () => ({ range }),
    template: '<DateRangeField v-model="range" />',
  }))
  const [start, end] = wrapper.findAll('input')
  await start.setValue('2026-08-18')
  expect(range.value).toEqual(['2026-08-18', ''])
  await end.setValue('2026-08-20')
  expect(range.value).toEqual(['2026-08-18', '2026-08-20'])
  await start.setValue('')
  expect(range.value).toEqual(['', '2026-08-20'])
  await end.setValue('')
  expect(range.value).toBeNull()
  wrapper.unmount()
})
