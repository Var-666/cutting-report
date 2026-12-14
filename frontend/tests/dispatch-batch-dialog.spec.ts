// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises as flush, mount } from '@vue/test-utils'
import { NInputNumber, NSelect } from 'naive-ui'
import { afterEach, test, vi } from 'vitest'
import { h, reactive, ref } from 'vue'
import type { DispatchBatchCreateRequest } from '../src/api/generated/types.gen'
import AppSelect from '../src/components/AppSelect.vue'
import DispatchBatchDialog from '../src/components/dispatch/DispatchBatchDialog.vue'
import { useCuttingDispatchBatch } from '../src/composables/useCuttingDispatchBatch'
import type { CuttingFile, CuttingStatus } from '../src/types/cutting'
import { setupSoybeanComponents } from '../src/vendor/soybean-admin/components'
import { cuttingFileKey } from '../src/utils/cuttingDispatchBatch'
import { stubTableLayout } from './table-layout-fixture.mjs'

enableAutoUnmount(afterEach)
const response = (data: unknown) => Response.json({ success: true, data })
const file = (id: string, name = 'Z806C080A001.gen'): CuttingFile => ({
  document_id: id, version_id: 'v1', version: 'V1', normalized_path: `files/${id}.gen`, document_no: name,
  pbs_info: null, operator: null, operator_job_no: null, operate_time: null, physical_version_no: null,
  physical_file_name: name, physical_file_date: null, physical_file_operator: null,
  physical_file_operator_job_no: null, physical_version_code: null, status: 'ready',
  status_label: '可派发', path_available: true, path_error: null,
})
const available: CuttingStatus = {
  can_push: true, can_download: true, can_query: true, safe_mode: false,
  pdm: { mode: 'sqlserver', enabled: true, label: 'PDM' },
  file_source: { mode: 'sqlserver', enabled: true, label: 'PDM', message: '' },
  file_server: { host: 'files.example.test', physical_root: null },
  magic_box: { configured: true, implemented: true, machine_ips: ['10.147.1.40', '10.147.1.38'] },
}

function mountDialog(files = [file('one'), file('two')]) {
  stubTableLayout()
  const inputs = { selectedFiles: ref(new Map(files.map(item => [cuttingFileKey(item), item]))),
    dispatchForm: reactive({ machineIp: '10.147.1.40' }), systemStatus: ref<CuttingStatus | null>(available), operatingId: ref(''),
    clearSelectedFiles: () => { inputs.selectedFiles.value = new Map() }, loadHistory: async () => {}, refreshVisibleFileStatuses: async () => {},
    loadFiles: async (page?: number) => { inputs.catalogPage = page }, catalogPage: undefined as number | undefined, showNotice() {},
  }
  let mountedState: ReturnType<typeof useCuttingDispatchBatch> | undefined
  const wrapper = mount({
    setup() {
      const state = useCuttingDispatchBatch(inputs)
      mountedState = state
      state.openPushBatch()
      return () => h(DispatchBatchDialog, { pushBatch: state.pushBatch, bulkQuantity: state.bulkQuantity.value, machineIp: inputs.dispatchForm.machineIp,
        machines: [{ machine_ip: '10.147.1.40', online: true, configured: true }, { machine_ip: '10.147.1.38', online: false, configured: true }],
        machineName: (ip: string) => ip.endsWith('.40') ? '20kW 切割机' : '30kW 切割机', canPush: inputs.systemStatus.value?.can_push ?? false,
        'onUpdate:bulkQuantity': (value: number) => { state.bulkQuantity.value = value },
        'onUpdate:machineIp': (value: string) => { inputs.dispatchForm.machineIp = value },
        onClose: state.closePushBatch, onSubmit: state.submitPushBatch, onApplyQuantity: state.applyBulkQuantity,
        onRemove: state.removePushBatchItem, onRetry: state.retryBatchItem, onCheck: state.checkBatchItem, onRefreshCatalog: state.refreshBatchCatalog,
      })
    },
  }, { attachTo: document.body, global: { plugins: [{ install: setupSoybeanComponents }], components: { AppSelect }, stubs: { teleport: true } } })
  assert.ok(mountedState)
  const button = (label: string) => wrapper.findAll<HTMLButtonElement>('button').find(node => node.text() === label)
  const field = (label: string) => wrapper.get<HTMLInputElement>(`input[aria-label="${label}"]`)
  return {
    state: mountedState, inputs, wrapper, button, field, text: () => wrapper.text(),
    enabled(label: string) { const target = button(label); assert.ok(target, label); return !target.element.disabled },
    async click(label: string) { const target = button(label); assert.ok(target, label); await target.trigger('click'); await flush() },
    async fill(label: string, value: string) {
      const number = wrapper.findAllComponents(NInputNumber).find(control => {
        const props = control.props('inputProps')
        return props?.name === label || Object.entries(props ?? {}).some(([name, value]) => name === 'aria-label' && value === label)
      })
      if (number) number.vm.$emit('update:value', value === '' ? null : Number(value))
      else await wrapper.get(`input[aria-label="${label}"]`).setValue(value)
      await flush()
    },
  }
}

test('batch dialog renders recognition/results separately and edits quantities and machine selection', async () => {
  const dialog = mountDialog()
  assert.equal(dialog.state.pushBatchDirty.value, false)
  for (const label of ['文件名', '识别材质', '识别板厚（mm）', '分段名', '20kW 切割机', '30kW 切割机']) assert.ok(dialog.text().includes(label), label)
  assert.ok(!dialog.text().includes('命名检查'))
  assert.ok(!dialog.text().includes('任务编号'))
  await dialog.fill('Z806C080A001.gen 数量', '0')
  assert.ok(dialog.text().includes('参数有误'))
  assert.equal(dialog.enabled('确认并顺序派发'), false)
  assert.ok(dialog.field('Z806C080A001.gen 材质'))
  assert.ok(dialog.field('Z806C080A001.gen 板厚'))
  assert.ok(dialog.field('Z806C080A001.gen 数量'))
  const machine = dialog.wrapper.getComponent(NSelect)
  const option = machine.props('options')?.find(item => String(item.label).includes('10.147.1.38'))
  assert.ok(option)
  machine.vm.$emit('update:value', option.value)
  await flush()
  assert.equal(dialog.inputs.dispatchForm.machineIp, '10.147.1.38')
  await dialog.fill('bulk_quantity', '3'); await dialog.click('应用到全部')
  assert.deepEqual(dialog.state.pushBatch.items.map(item => item.quantity), [3, 3])
  await dialog.fill('Z806C080A001.gen 板厚', '9')
  assert.equal(dialog.enabled('确认并顺序派发'), true)
  assert.equal(dialog.state.pushBatchDirty.value, true)
  dialog.state.closePushBatch()
  dialog.state.openPushBatch()
  await flush()
  assert.equal(dialog.state.pushBatchDirty.value, false)
  assert.equal(dialog.inputs.dispatchForm.machineIp, '10.147.1.40')
  assert.deepEqual(dialog.state.pushBatch.items.map(item => item.quantity), [1, 1])
})

test('tank files dispatch with all four optional parameters left blank', async () => {
  const name = 'GTBB008X7NI901.gen'
  const calls: { path: string; body: RequestInit['body'] }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (value, options) => {
    const url = new URL(String(value), 'http://localhost')
    calls.push({ path: url.pathname, body: options?.body })
    if (url.pathname.endsWith('/batch')) return response({ items: [{ document_id: 'manual', status: 'created', dispatch: { dispatch_id: 'tank-task' } }] })
    if (url.pathname.endsWith('/execute')) return response({})
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  const dialog = mountDialog([file('manual', name)])
  await dialog.fill(`${name} 数量`, '')
  assert.equal(dialog.enabled('确认派发'), true)
  await dialog.click('确认派发')
  assert.deepEqual(JSON.parse(String(calls[0].body)).items, [{
    document_id: 'manual', version_id: 'v1', file_path: 'files/manual.gen',
    material: null, thickness: null, quantity: 1,
  }])
  assert.deepEqual(calls[1], { path: '/api/v1/cutting/dispatches/tank-task/execute', body: undefined })
  assert.ok(dialog.text().includes('已推送 1'))
})

test('removing a row updates selected files', async () => {
  const dialog = mountDialog([file('manual', 'GTBB008X7NI901.gen')])
  await dialog.click('移除')
  assert.equal(dialog.inputs.selectedFiles.value.size, 0)
  assert.equal(dialog.state.pushBatch.visible, false)
})

test('an overlong inferred segment is left blank and remains editable', () => {
  const name = 'Z' + 'A'.repeat(81) + '080A001.gen'
  const dialog = mountDialog([file('long-segment', name)])
  assert.equal(dialog.button('应用到全部'), undefined)
  assert.equal(dialog.wrapper.get('.push-batch-file').attributes('title'), name)
  const segment = dialog.field(name + ' 分段名')
  assert.equal(segment.element.value, '')
  assert.equal(segment.element.disabled, false)
  assert.equal(dialog.enabled('确认派发'), true)
})

test('saving locks controls and executes in order, then shows independent dispatch results', async () => {
  const calls: string[] = []
  const pending: Array<() => void> = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (value, options) => {
    const url = new URL(String(value), 'http://localhost')
    calls.push(url.pathname)
    if (url.pathname.endsWith('/batch')) {
      const body: DispatchBatchCreateRequest = JSON.parse(String(options?.body))
      return response({ items: body.items.map((item, index) => ({ ...item, status: 'created', dispatch: { dispatch_id: `d${index + 1}` } })) })
    }
    if (url.pathname.endsWith('/execute')) return new Promise(resolve => pending.push(() => resolve(response({}))))
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  const dialog = mountDialog()
  await dialog.click('确认并顺序派发')
  assert.deepEqual(calls, ['/api/v1/cutting/dispatches/batch', '/api/v1/cutting/dispatches/d1/execute'])
  assert.equal(dialog.wrapper.get<HTMLButtonElement>('button[aria-label="关闭批量推送窗口"]').element.disabled, true)
  assert.equal(dialog.wrapper.get('[role="dialog"]').attributes('aria-busy'), 'true')
  await dialog.click('顺序派发中…')
  assert.equal(calls.length, 2)
  pending[0](); await flush()
  assert.equal(calls.at(-1), '/api/v1/cutting/dispatches/d2/execute')
  pending[1](); await flush()
  assert.equal(dialog.state.pushBatch.saving, false)
  assert.ok(dialog.text().includes('已推送 2'))
  for (const label of ['派发状态', '任务编号', '处理说明']) assert.ok(dialog.text().includes(label), label)
  assert.ok(dialog.text().includes('d1') && dialog.text().includes('d2'))
  assert.equal(dialog.inputs.selectedFiles.value.size, 0)
  await dialog.click('完成')
  assert.equal(dialog.state.pushBatch.visible, false)
})

test('uncertain results expose status checking and only permit an explicitly verified matching retry', async () => {
  const dialog = mountDialog([file('one')])
  const item = dialog.state.pushBatch.items[0]
  Object.assign(item, { status: 'failed', dispatchId: 'existing', error: '上传结果待核对', retryable: false })
  dialog.state.pushBatch.resultsReady = true; await flush()
  assert.equal(dialog.button('重试当前任务'), undefined)
  assert.ok(dialog.text().includes('上传结果待核对的任务须先检查魔盒'))
  let executions = 0
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, options) => {
    if (options?.method === 'POST') { executions++; return response({}) }
    return response({ document_id: 'one', version_id: 'v1', relative_path: 'files/one.gen', machine_ip: '10.147.1.40', material: 'A0', thickness: 8, quantity: 1, can_execute: true, status: 'push_failed' })
  })
  await dialog.click('核对状态')
  assert.equal(executions, 0)
  assert.ok(dialog.button('重试当前任务'))
  await dialog.click('重试当前任务')
  assert.equal(executions, 1)
  item.status = 'failed'; item.error = '版本已变化'; await flush()
  assert.equal(dialog.button('重试当前任务'), undefined)
  await dialog.click('刷新清单重选')
  assert.equal(dialog.inputs.catalogPage, 1)
  assert.equal(dialog.state.pushBatch.visible, false)
})
