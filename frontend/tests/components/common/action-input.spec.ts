// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import ActionInput from '@/components/common/ActionInput.vue'

enableAutoUnmount(afterEach)

test('密码显隐保留输入、校验与表单字段，不触发表单提交', async ({ onTestFinished }) => {
  const form = document.createElement('form')
  document.body.append(form)
  onTestFinished(() => form.remove())
  let submissions = 0
  form.onsubmit = event => { event.preventDefault(); submissions++ }
  const wrapper = mount(ActionInput, {
    attachTo: form,
    props: { type: 'password', modelValue: '' },
    attrs: { name: 'password', required: true, autocomplete: 'current-password' },
  })
  const input = wrapper.get('input')
  expect(input.element.validity.valueMissing).toBe(true)
  await input.setValue('example')
  expect(wrapper.emitted('update:modelValue')).toEqual([['example']])
  await wrapper.setProps({ modelValue: 'example' })
  await wrapper.get('button[aria-label="显示密码"]').trigger('click')
  expect(input.element.type).toBe('text')
  expect(input.element.autocomplete).toBe('current-password')
  expect(new FormData(form).get('password')).toBe('example')
  await wrapper.get('button[aria-label="隐藏密码"]').trigger('click')
  expect(input.element.type).toBe('password')
  expect(submissions).toBe(0)
  expect(wrapper.emitted('clear')).toBeUndefined()
  await wrapper.setProps({ disabled: true })
  expect(input.element.disabled).toBe(true)
  expect(wrapper.get('button').element.disabled).toBe(true)
})

test('清空搜索只发一次更新并把焦点放回搜索框', async () => {
  const wrapper = mount(ActionInput, { attachTo: document.body, props: { modelValue: '项目' } })
  const clear = wrapper.get('button[aria-label="清空"]')
  ;(clear.element as HTMLButtonElement).focus()
  await clear.trigger('click')
  await wrapper.setProps({ modelValue: '' })
  expect(wrapper.emitted('update:modelValue')).toEqual([['']])
  expect(wrapper.emitted('clear')).toHaveLength(1)
  expect(document.activeElement).toBe(wrapper.get('input').element)
  expect(wrapper.find('button').exists()).toBe(false)
})
