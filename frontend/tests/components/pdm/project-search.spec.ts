// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, onTestFinished, test, vi } from 'vitest'
import PdmMultiSelect from '@/components/pdm/PdmMultiSelect.vue'

enableAutoUnmount(afterEach)
beforeEach(() => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
})

const first = { label: '长江 · CMYZ0177', value: 'p1' }
const second = { label: '远洋 · CMYZ0188', value: 'p2' }

async function openProjects() {
  const view = mount(PdmMultiSelect, {
    attachTo: document.body,
    props: { id: 'projects', label: '选择项目', projectPicker: true, options: [first], modelValue: [] as string[] },
  })
  await view.get('button').trigger('click')
  await flushPromises()
  const popup = new DOMWrapper(document.querySelector('[role="listbox"]')!)
  const search = popup.get('input')
  const results = () => popup.findAll('[role="option"]').filter(option => option.isVisible()).map(option => option.text())
  return { view, popup, search, results }
}

test('搜索中刷新目录，新增和移除匹配的船号时同步更新结果和空提示', async () => {
  const { view, popup, search, results } = await openProjects()
  await search.setValue('cmyz0188')
  expect(popup.text()).toContain('没有匹配项')
  await view.setProps({ options: [first, second, { label: '海岳', value: 'p3' }] })
  expect(search.element.value).toBe('cmyz0188')
  expect(results()).toEqual([second.label])
  expect(popup.text()).not.toContain('没有匹配项')
  await view.setProps({ options: [first] })
  expect(results()).toEqual([])
  expect(popup.text()).toContain('没有匹配项')
  await search.setValue('')
  expect(results()).toEqual([first.label])
})

test('同一项目改名后可立即搜到新名称，旧名称不再匹配，回车仍选择原项目 ID', async () => {
  const { view, search, results } = await openProjects()
  const renamed = { ...first, label: '江南 · CMYZ0177' }
  await search.setValue('江南')
  expect(results()).toEqual([])
  await view.setProps({ options: [renamed] })
  expect(results()).toEqual([renamed.label])
  await search.setValue('长江')
  expect(results()).toEqual([])
  await search.setValue('江南 0177')
  await flushPromises()
  await search.trigger('keydown', { key: 'Enter', code: 'Enter' })
  await flushPromises()
  expect(view.emitted('update:modelValue')).toEqual([[[first.value]]])
  expect(search.element.value).toBe('')
})

test('多选保留未填写的空值，选中后可以继续搜索和取消选择', async () => {
  const options = [{ value: '', label: '未填写' }, ...Array.from({ length: 6 }, (_, index) => ({
    value: String(index), label: '区域' + index,
  }))]
  const view = mount(PdmMultiSelect, {
    attachTo: document.body,
    props: { id: 'areas', label: '区域', options, modelValue: ['2'] },
  })
  await view.get('button').trigger('click')
  await flushPromises()
  const popup = new DOMWrapper(document.querySelector('[role="listbox"]')!)
  const search = popup.get('input')
  await search.setValue('未填写')
  await popup.get('[role="option"]').trigger('click')
  expect(view.emitted('update:modelValue')).toEqual([[['2', '']]])
  await view.setProps({ modelValue: ['2', ''] })
  expect(search.element.value).toBe('')
  expect(popup.findAll('[aria-selected="true"]').map(item => item.text())).toEqual(['未填写', '区域2'])
  await search.setValue('区域2')
  await popup.get('[role="option"]').trigger('click')
  expect(view.emitted('update:modelValue')?.at(-1)).toEqual([['']])
})

test('项目多选不回填内部编号，选定后保持展开并可继续搜索', async () => {
  const view = mount(PdmMultiSelect, {
    attachTo: document.body,
    props: { id: 'project', label: '项目', projectPicker: true, options: [first, second], modelValue: ['p1'] },
  })
  const trigger = view.get('button')
  await trigger.trigger('click')
  await flushPromises()
  const popup = new DOMWrapper(document.querySelector('[role="listbox"]')!)
  const search = popup.get('input')
  expect(search.element.value).toBe('')
  await search.setValue('0188')
  await popup.get('[role="option"]').trigger('click')
  expect(view.emitted('update:modelValue')).toEqual([[['p1', 'p2']]])
  await view.setProps({ modelValue: ['p1', 'p2'] })
  expect(trigger.attributes('aria-expanded')).toBe('true')
  expect(trigger.text()).toContain('+1')
  expect(search.element.value).toBe('')
  await search.setValue('长江')
  expect(popup.get('[role="option"]').text()).toBe(first.label)
  await popup.get('[role="option"]').trigger('click')
  expect(view.emitted('update:modelValue')?.at(-1)).toEqual([['p2']])
  await view.setProps({ modelValue: ['p2'] })
  expect(popup.findAll('[role="option"]').map(option => option.text())).toEqual([second.label, first.label])
  await trigger.trigger('click')
  await flushPromises()
  await trigger.trigger('click')
  await flushPromises()
  const reopened = new DOMWrapper(document.querySelector('[role="listbox"]')!)
  expect(reopened.get('[role="option"]').text()).toBe(second.label)
  await reopened.get('input').setValue('0177')
  expect(reopened.get('[role="option"]').text()).toBe(first.label)
})
