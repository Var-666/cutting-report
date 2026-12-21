// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test } from 'vitest'
import { h, ref } from 'vue'
import NumberField from '@/components/common/NumberField.vue'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import { useConfirm } from '@/composables/useConfirm'

enableAutoUnmount(afterEach)

test('板厚保留小数、清空和零的区别，越界和步长不符不能被静默修正', async () => {
  const value = ref<number | null>(12)
  const form = mount({
    components: { NumberField },
    setup: () => ({ value }),
    template: '<form><NumberField v-model="value" :min="0.01" :max="1000" :step="0.01" required /></form>',
  })
  const input = form.get('input')
  await input.setValue('')
  expect(value.value).toBeNull()
  expect(input.element.validity.valueMissing).toBe(true)
  await input.setValue('0')
  expect(value.value).toBe(0)
  expect(input.element.validity.rangeUnderflow).toBe(true)
  await input.setValue('1001')
  await input.trigger('blur')
  expect(value.value).toBe(1001)
  expect(input.element.validity.rangeOverflow).toBe(true)
  await input.setValue('12.345')
  await input.trigger('blur')
  expect(value.value).toBe(12.345)
  expect(input.element.validity.stepMismatch).toBe(true)
  await input.setValue('12.35')
  expect(input.element.validity.valid).toBe(true)
  await input.trigger('keydown', { key: 'ArrowUp' })
  expect(value.value).toBe(12.36)
})

test('删除计划弹窗取消返回 false，明确确认后只提交一次', async () => {
  const results: boolean[] = []
  const editor = {
    setup() {
      const confirm = useConfirm()
      async function remove() {
        results.push(await confirm({ type: 'error', title: '删除计划？', content: '测试计划', positiveText: '删除定时任务' }))
      }
      return () => h('button', { onClick: remove }, '删除')
    },
  }
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body, global: { plugins: [createPinia()] }, slots: { default: () => h(editor) },
  })
  const page = new DOMWrapper(document.body)
  for (const text of ['取消', '删除定时任务']) {
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const dialog = page.get('[role="alertdialog"]')
    expect(dialog.text()).toContain('测试计划')
    await dialog.findAll('button').find(button => button.text() === text)!.trigger('click')
    await flushPromises()
    expect(page.find('[role="alertdialog"]').exists()).toBe(false)
  }
  expect(results).toEqual([false, true])
})
