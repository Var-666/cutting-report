// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { reactive } from 'vue'
import AppSelect from '@/components/common/AppSelect.vue'
import DispatchBatchDialog from '@/components/dispatch/DispatchBatchDialog.vue'
import type { PushBatchState } from '@/composables/useCuttingDispatchBatch'
import { parseCuttingInstructionFilename } from '@/utils/cuttingInstructionName'
import type { PushBatchItem } from '@/utils/cuttingDispatchBatch'

enableAutoUnmount(afterEach)

function item(filename: string, quantity: number): PushBatchItem {
  return {
    filename, referenceKey: filename, documentId: filename, filePath: filename, versionId: null,
    version: '1', parsed: null, segmentName: '', material: 'A0', thickness: 10, quantity,
    status: 'pending', dispatchId: '', retryable: false, error: '',
  }
}

test('多个参数有误时依次定位未修正的文件，保留其他输入，仅确认有效文件', async ({ onTestFinished }) => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  const batch = reactive<PushBatchState>({
    visible: true, saving: false, resultsReady: false, completed: 0, total: 3, currentFilename: '', error: '',
    items: [item('first.gen', 0), item('good.gen', 4), item('last.gen', 10001)],
  })
  const wrapper = mount(DispatchBatchDialog, {
    props: {
      pushBatch: batch, machines: [], machineName: ip => ip, machineIp: '192.0.2.1', canPush: true, bulkQuantity: 1,
    },
    global: { components: { AppSelect } },
  })
  await flushPromises()
  const dialog = new DOMWrapper(document.body).get('[role="dialog"]')
  const submit = dialog.get('footer button:last-child')
  const rows = dialog.findAll('tbody tr')
  const locate = () => dialog.get('.push-batch-review button').trigger('click')
  expect(submit.attributes('disabled')).toBeUndefined()
  expect(submit.text()).toContain('确认派发 1 个文件')
  await locate()
  expect(document.activeElement).toBe(rows[0].element)
  await rows[0].get('input[aria-label="first.gen 数量"]').setValue('2')
  expect(dialog.get('[role="alert"]').text()).toContain('last.gen')
  expect(submit.attributes('disabled')).toBeUndefined()
  expect(submit.text()).toContain('确认派发 2 个文件')
  await locate()
  expect(document.activeElement).toBe(rows[2].element)
  await rows[2].get('input[aria-label="last.gen 数量"]').setValue('10000')
  expect(dialog.find('[role="alert"]').exists()).toBe(false)
  expect(submit.attributes('disabled')).toBeUndefined()
  expect(batch.items.map(row => row.quantity)).toEqual([2, 4, 10000])
  await submit.trigger('click')
  expect(wrapper.emitted('submit')).toHaveLength(1)
})

test('多机必须主动选择，确认区核对设备、IP 和文件数量', async () => {
  const wrapper = mount(DispatchBatchDialog, {
    props: {
      pushBatch: { visible: true, saving: false, resultsReady: false, completed: 0, total: 2, currentFilename: '', error: '',
        items: [item('first.gen', 1), { ...item('last.gen', 2), version: 'V2' }] },
      machines: ['192.0.2.1', '192.0.2.2'].map(machine_ip => ({ machine_ip, online: true, configured: true })),
      machineName: ip => ip.endsWith('2') ? '二号机' : '一号机', machineIp: '', canPush: true, bulkQuantity: 1,
    },
    global: { components: { AppSelect } },
  })
  await flushPromises()
  const dialog = new DOMWrapper(document.body).get('[role="dialog"]')
  const submit = dialog.get('footer button:last-child')
  const version = dialog.findAll('th').findIndex(th => th.text() === '版本')
  expect(version).toBeGreaterThan(0)
  expect(dialog.findAll('tbody tr').map(row => row.findAll('td')[version].text())).toEqual(['1', 'V2'])
  expect(submit.attributes('disabled')).toBeDefined()
  expect(dialog.get('[role="combobox"]').text()).toContain('请选择目标机床')
  await wrapper.setProps({ machineIp: '192.0.2.2' })
  expect(dialog.get('footer').text()).toContain('二号机 · 192.0.2.2')
  expect(submit.text()).toContain('2 个文件')
  expect(submit.attributes('disabled')).toBeUndefined()
})

test('识别到的分段也能修改或清空', async () => {
  const filename = 'SABC123-旧版.gen'
  const parsed = parseCuttingInstructionFilename(filename)
  const row = reactive({ ...item(filename, 1), parsed, segmentName: parsed!.intermediateProduct })
  mount(DispatchBatchDialog, {
    props: {
      pushBatch: { visible: true, saving: false, resultsReady: false, completed: 0, total: 1, currentFilename: '', error: '', items: [row] },
      machines: [], machineName: ip => ip, machineIp: '192.0.2.1', canPush: true, bulkQuantity: 1,
    },
    global: { components: { AppSelect } },
  })
  await flushPromises()
  const field = new DOMWrapper(document.body).get('input[aria-label="SABC123-旧版.gen 分段名"]')
  await field.setValue('410S')
  expect(row.segmentName).toBe('410S')
  await field.setValue('')
  expect(row.segmentName).toBe('')
  expect(new DOMWrapper(document.body).get('footer button:last-child').attributes('disabled')).toBeUndefined()
})

test('能否重试取决于任务状态，错误文字变化仍能刷新重选', async () => {
  const failed = { ...item('manual.nc', 1), status: 'failed' as const, dispatchId: 'old', retryable: true, error: '版本已变化' }
  const pending = { ...failed, dispatchId: 'unknown', referenceKey: 'unknown', retryable: false, error: '请求中断' }
  const wrapper = mount(DispatchBatchDialog, {
    props: {
      pushBatch: { visible: true, saving: false, resultsReady: true, completed: 2, total: 2, currentFilename: '', error: '', items: [failed, pending] },
      machines: [], machineName: ip => ip, machineIp: '192.0.2.1', canPush: true, bulkQuantity: 1,
    },
    global: { components: { AppSelect } },
  })
  await flushPromises()
  const dialog = new DOMWrapper(document.body).get('[role="dialog"]')
  const retry = dialog.findAll('tbody button').filter(button => button.text() === '重试当前任务')
  expect(retry).toHaveLength(1)
  await retry[0].trigger('click')
  expect(wrapper.emitted('retry')).toEqual([[failed]])
  await dialog.get('footer button').trigger('click')
  expect(wrapper.emitted('refreshCatalog')).toHaveLength(1)
})
