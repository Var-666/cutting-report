// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import WorkshopCorrectionDialog from '@/components/workshop/WorkshopCorrectionDialog.vue'
import AppSelect from '@/components/common/AppSelect.vue'

enableAutoUnmount(afterEach)

test('常用原因重复选择不清空，手写覆盖后取消高亮，保存中不能再选', async () => {
  const correction = {
    visible: true, loading: false, saving: false, row: null, action: 'revoke' as const,
    workerId: '', reason: '', error: '', workers: [], audits: [],
  }
  const preset = '任务信息有误，需重新核对'
  const dialog = mount(WorkshopCorrectionDialog, {
    attachTo: document.body,
    global: { components: { AppSelect } },
    props: {
      correction, isWorker: true, availableWorkers: [], visibleCorrectionReasonPresets: [preset],
      action: 'revoke', workerId: '', reason: '',
    },
  })
  await flushPromises()
  const panel = new DOMWrapper(document.querySelector('[role="dialog"]')!)
  const choice = panel.get<HTMLButtonElement>('[aria-label="常用更正原因"] button')
  const reason = panel.get('textarea')
  await choice.trigger('click')
  expect(dialog.emitted('reason')).toEqual([[preset]])
  await dialog.setProps({ reason: preset })
  expect(reason.element.value).toBe(preset)
  await choice.trigger('click')
  expect(dialog.emitted('reason')?.[1]).toEqual([preset])
  expect(choice.attributes('aria-pressed')).toBe('true')
  await reason.setValue('工号录入错误')
  expect(dialog.emitted('update:reason')).toEqual([['工号录入错误']])
  await dialog.setProps({ reason: '工号录入错误' })
  expect(choice.attributes('aria-pressed')).toBe('false')
  await dialog.setProps({ correction: { ...correction, saving: true } })
  expect(choice.element.disabled).toBe(true)
  expect(reason.element.disabled).toBe(true)
  expect(dialog.emitted('submit')).toBeUndefined()
})

test('管理员从撤销切到改派后必须选择目标工人，保存期间锁定方式，历史记录仍可核对', async () => {
  const audit = {
    audit_id: 'a', task_id: 't', report_id: null, action: 'revoke', action_label: '撤销确认',
    previous_worker_id: 'w', previous_worker_name: '原工人', new_worker_id: null, new_worker_name: null,
    operated_by_id: 'u', operated_by_name: '班长', operated_by_role: 'admin', operated_at: '2026-10-02T11:00:00+08:00',
    scope_machine_no: 'Cutter01', reason: '班组核对后更正',
  }
  const correction = {
    visible: true, loading: false, saving: false, row: null, action: 'revoke' as const,
    workerId: '', reason: '', error: '', workers: [], audits: [audit],
  }
  const dialog = mount(WorkshopCorrectionDialog, {
    attachTo: document.body, global: { components: { AppSelect } },
    props: { correction, isWorker: false, availableWorkers: [], visibleCorrectionReasonPresets: [],
      action: 'revoke', workerId: '', reason: '' },
  })
  await flushPromises()
  const panel = new DOMWrapper(document.querySelector('[role="dialog"]')!)
  expect(panel.get('[role="radio"][value="revoke"]').attributes('aria-checked')).toBe('true')
  expect(panel.find('[role="combobox"]').exists()).toBe(false)
  const reassign = panel.get<HTMLButtonElement>('[role="radio"][value="reassign"]')
  reassign.element.closest('label')!.click()
  await flushPromises()
  expect(dialog.emitted('update:action')).toEqual([['reassign']])
  await dialog.setProps({ action: 'reassign' })
  expect(panel.get('[role="combobox"]').attributes('aria-required')).toBe('true')
  expect(panel.findAll('footer button').at(-1)!.attributes('disabled')).toBeDefined()
  await dialog.setProps({ workerId: 'new-worker' })
  expect(panel.findAll('footer button').at(-1)!.attributes('disabled')).toBeUndefined()
  await dialog.setProps({ correction: { ...correction, saving: true } })
  expect(panel.get<HTMLButtonElement>('[role="radio"][value="revoke"]').element.disabled).toBe(true)
  const history = panel.get('article').text()
  for (const part of ['撤销确认', '原工人 → 待确认', '班长', audit.reason]) expect(history).toContain(part)
  expect(dialog.emitted('submit')).toBeUndefined()
})
