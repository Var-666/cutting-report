import assert from 'node:assert/strict'
import { afterEach, test } from 'vitest'
import { ref } from 'vue'
import type { CuttingFile, CuttingStatus } from '../src/types/cutting'
import type { DispatchBatchCreateRequest } from '../src/api/generated/types.gen'
import { executeCuttingDispatch, getCuttingDispatch } from '../src/api/dispatch'
import { useCuttingDispatchBatch } from '../src/composables/useCuttingDispatchBatch'
import { parseCuttingInstructionFilename } from '../src/utils/cuttingInstructionName'
import { matchesDispatchParameters, batchItemError } from '../src/utils/cuttingDispatchBatch'
import { dispatchReady, selectableFile } from './dispatch-test-data'
import { reportCache } from '../src/api/reportCache'

const originalFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = originalFetch
  reportCache.invalidate('cutting:')
})

type BatchEndpoints = {
  executeCuttingDispatch?: (id: string) => Promise<unknown>
  getCuttingDispatch?: (id: string) => Promise<unknown>
}

function batchWorkflow(api: BatchEndpoints = {}) {
  const calls = { create: [] as DispatchBatchCreateRequest[], execute: [] as string[], refresh: 0 }
  const inputs = {
    selectedFiles: ref(new Map([['one', selectableFile('one')], ['two', selectableFile('two')]])),
    dispatchForm: { machineIp: '10.147.1.40' }, systemStatus: ref<CuttingStatus | null>(dispatchReady), operatingId: ref(''),
    clearSelectedFiles: () => { inputs.selectedFiles.value = new Map() },
    loadHistory: async () => { calls.refresh++ }, refreshVisibleFileStatuses: async () => { calls.refresh++ },
    loadFiles: async () => {}, showNotice() {},
  }
  globalThis.fetch = async (input, options) => {
    const { pathname } = new URL(String(input), 'http://localhost')
    const path = pathname.replace('/api/v1/cutting/dispatches/', '')
    if (path === 'batch' && options?.method === 'POST' && typeof options.body === 'string') {
      const payload = JSON.parse(options.body) as DispatchBatchCreateRequest
      calls.create.push(payload)
      const items = payload.items.map((item, index) => ({ ...item, status: 'created', dispatch: { dispatch_id: `d${index + 1}` } }))
      return Response.json({ success: true, data: { items } })
    }
    const [id, action] = path.split('/')
    if (action === 'execute' && options?.method === 'POST') {
      calls.execute.push(id)
      return Response.json({ success: true, data: await api.executeCuttingDispatch?.(id) ?? {} })
    }
    if (api.getCuttingDispatch) return Response.json({ success: true, data: await api.getCuttingDispatch(id) })
    throw new Error('状态不可用')
  }
  const state = useCuttingDispatchBatch(inputs)
  state.openPushBatch()
  return { ...state, inputs, calls }
}

const flushDispatch = () => new Promise<void>(resolve => setImmediate(resolve))

test('standard cutting instruction names provide material and thickness for dispatch', () => {
  assert.deepEqual(parseCuttingInstructionFilename('P101C100A001.GEN'), {
    instructionType: 'P',
    instructionTypeLabel: '拼板',
    intermediateProduct: '101C',
    thickness: 10,
    materialCode: 'A0',
    material: 'A0',
    sequence: '01',
  })
  assert.equal(parseCuttingInstructionFilename('s201c090a204.txt')?.material, 'a2')
  assert.equal(parseCuttingInstructionFilename('W102C125A606.GEN')?.material, 'A6')
  assert.equal(parseCuttingInstructionFilename('L301C080SS12.GEN')?.material, 'SS')
  assert.equal(parseCuttingInstructionFilename('L301C080SS12.GEN')?.thickness, 8)
})

test('confirmed Z-prefixed files use standard material and thickness without manual input', () => {
  for (let sequence = 1; sequence <= 5; sequence += 1) {
    const filename = `Z806C080A0${String(sequence).padStart(2, '0')}.gen`
    assert.deepEqual(parseCuttingInstructionFilename(filename), {
      instructionType: 'Z', instructionTypeLabel: 'Z', intermediateProduct: '806C',
      thickness: 8, materialCode: 'A0', material: 'A0', sequence: String(sequence).padStart(2, '0'),
    })
    assert.equal(parseCuttingInstructionFilename(filename.toLowerCase())?.thickness, 8)
  }
})

test('non-standard cutting instruction names are ignored', () => {
  for (const filename of [
    'PK-301CPS1.GEN',
    'prefix-P101C100A001.GEN',
    'P101C000A001.GEN',
    'P403P08A601.GEN',
    'P403P080.GEN',
    'P101C100A.GEN',
    'P101C100A001.PDF',
    'Z806C000A001.gen',
    'Z806C080B.gen',
    'Z806C080A001.pdf',
    'X806C080A001.gen',
  ]) {
    assert.equal(parseCuttingInstructionFilename(filename), null)
  }
})

test('dispatch parameters depend on material and thickness, not the product code or suffix', () => {
  for (const filename of ['P403P080A601', 'P403P080A601B.gen', 'P403P080A6', 'P403P080A600.gen', 'P12X080A601AB.txt', 'folder\\P403P080A601C.GEN']) {
    const parsed = parseCuttingInstructionFilename(filename)
    assert.equal(parsed?.material, 'A6', filename)
    assert.equal(parsed?.thickness, 8, filename)
  }
  const parsed = parseCuttingInstructionFilename('p403p135a001b.gen')
  assert.equal(parsed?.material, 'a0')
  assert.equal(parsed?.thickness, 13.5)
  assert.equal(parseCuttingInstructionFilename('P403P080A601B135A001.gen')?.thickness, 8, 'the first parameter prefix wins')
})

test('any two-character material code is filled verbatim without a grade mapping or manual override', () => {
  const batch = batchWorkflow()
  const createPushBatchItem = (file: CuttingFile) => {
    batch.closePushBatch()
    batch.inputs.selectedFiles.value = new Map([[file.document_id, file]])
    batch.openPushBatch()
    return batch.pushBatch.items[0]
  }
  for (const code of ['A0', 'A2', 'A6', 'SS', 'B0', 'A7', 'X9', '7X', '00', 'q7', '@0', '中钢', '🧪0']) {
    const filename = `S803C320${code}01L.gen`
    const parsed = parseCuttingInstructionFilename(filename)
    assert.equal(parsed?.materialCode, code)
    assert.equal(parsed?.material, code)
    assert.equal(parsed?.thickness, 32)
    const item = createPushBatchItem({ ...selectableFile(code, filename), normalized_path: filename })
    assert.equal(item.material, code)
  }
  assert.equal(parseCuttingInstructionFilename('S306C095A602L.gen')?.material, 'A6')
})

test('tank files submit with manual parameters and keep their independent dispatch reference', async () => {
  const batch = batchWorkflow()
  batch.closePushBatch()
  batch.inputs.selectedFiles.value = new Map([['manual', selectableFile('manual', 'GTBB008X7NI901.gen')]])
  batch.openPushBatch()
  Object.assign(batch.pushBatch.items[0], { segmentName: '806C', material: 'A0', thickness: 8 })
  await batch.submitPushBatch()
  assert.deepEqual(batch.calls.create[0], { machine_ip: '10.147.1.40', items: [{
    document_id: 'manual', version_id: 'v1', file_path: 'files/manual.gen',
    material: 'A0', thickness: 8, quantity: 1,
  }] })
})

test('changing recognized parameters sends the entered thickness without a separate confirmation', async () => {
  const batch = batchWorkflow()
  const item = batch.pushBatch.items[0]
  item.thickness = 9
  await batch.submitPushBatch()
  assert.equal(batch.calls.create[0].items[0].thickness, 9)
})

test('retry only continues a matching dispatch after reading its current status', async () => {
  const current = {
    document_id: 'doc-1', version_id: 'v2', relative_path: 'project/file.GEN',
    machine_ip: '10.1.133.197', material: 'AH36', thickness: 12, quantity: 2,
  }
  const selected = {
    documentId: 'doc-1', versionId: 'v2', filePath: 'project\\file.GEN',
    material: 'AH36', thickness: 12, quantity: 2,
  }
  assert.equal(matchesDispatchParameters(current, selected, '10.1.133.197'), true)
  for (const changed of [
    { version_id: 'v3' }, { relative_path: 'project/other.GEN' },
    { machine_ip: '10.1.133.198' }, { material: 'AH32' },
    { thickness: 10 }, { quantity: 3 },
  ]) {
    assert.equal(matchesDispatchParameters({ ...current, ...changed }, selected, '10.1.133.197'), false)
  }
  const blankInput = { ...selected, material: '', thickness: '', quantity: null }
  const savedDefaults = { ...current, material: null, thickness: null, quantity: 1 }
  assert.equal(matchesDispatchParameters(savedDefaults, blankInput, '10.1.133.197'), true)
  assert.equal(matchesDispatchParameters({ ...savedDefaults, thickness: 0 }, blankInput, '10.1.133.197'), false)

  const calls: string[] = []
  globalThis.fetch = async (url) => {
    calls.push(String(url))
    return Response.json({ success: true, data: { ...current, can_execute: false, stage: 'upload_unknown' } })
  }
  const status = await getCuttingDispatch('task/1')
  assert.equal(status.can_execute, false)
  assert.deepEqual(calls, ['/api/v1/cutting/dispatches/task%2F1'])

})

test('dispatch segments are recognized when available and may be empty', () => {
  const batch = batchWorkflow()
  const createPushBatchItem = (file: CuttingFile) => {
    batch.closePushBatch()
    batch.inputs.selectedFiles.value = new Map([[file.document_id, file]])
    batch.openPushBatch()
    return batch.pushBatch.items[0]
  }
  const standard = createPushBatchItem(selectableFile('standard', 'Z806C080A001.gen'))
  assert.equal(standard.segmentName, '806C')
  assert.equal(batchItemError(standard), '')
  const manual = createPushBatchItem(selectableFile('manual', 'custom.gen'))
  assert.equal(batchItemError(manual), '')
  manual.segmentName = '806C'
  assert.equal(batchItemError(manual), '')
  manual.segmentName = '806\nC'
  assert.ok(batchItemError(manual).includes('控制字符'))
})

test('execute API sends the manual segment without changing the file reference', async () => {
  const calls: { url: string; body?: BodyInit | null }[] = []
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), body: options?.body })
    return Response.json({ success: true, data: { status: 'sent' } })
  }
  await executeCuttingDispatch('task/1', '806C')
  assert.deepEqual(calls, [{ url: '/api/v1/cutting/dispatches/task%2F1/execute', body: JSON.stringify({ segment_name: '806C' }) }])
})

test('batch composable preserves sequential execution, blocks concurrent submit and refreshes both result consumers', async () => {
  const pending: { id: string; resolve: (result: unknown) => void }[] = []
  const batch = batchWorkflow({ executeCuttingDispatch: id => new Promise<unknown>(resolve => pending.push({ id, resolve })) })
  const run = batch.submitPushBatch()
  await flushDispatch()
  assert.equal(batch.pushBatch.saving, true)
  assert.deepEqual(pending.map(item => item.id), ['d1'])
  await batch.submitPushBatch()
  assert.equal(batch.calls.create.length, 1)
  assert.deepEqual(batch.calls.create[0].items.map(item => item.document_id), ['one', 'two'])
  pending[0].resolve({})
  await flushDispatch()
  assert.deepEqual(pending.map(item => item.id), ['d1', 'd2'])
  pending[1].resolve({})
  await run
  assert.equal(batch.pushBatch.saving, false)
  assert.equal(batch.pushBatch.resultsReady, true)
  assert.equal(batch.pushBatch.completed, 2)
  assert.equal(batch.inputs.selectedFiles.value.size, 0)
  assert.equal(batch.calls.refresh, 2)
  assert.deepEqual(batch.pushBatch.items.map(item => item.status), ['sent', 'sent'])
})

test('batch composable validates before creating tasks and preserves an uncertain execution for explicit status checking', async () => {
  const batch = batchWorkflow({ executeCuttingDispatch: async () => { throw new Error('连接中断') } })
  batch.pushBatch.items[0].thickness = -1
  await batch.submitPushBatch()
  assert.equal(batch.calls.create.length, 0)
  assert.equal(batch.invalidBatchCount.value, 1)
  assert.ok(batch.pushBatch.error)
  batch.pushBatch.items[0].thickness = ''
  await batch.submitPushBatch()
  assert.equal(batch.calls.create.length, 1)
  assert.equal(batch.pushBatch.saving, false)
  assert.equal(batch.inputs.operatingId.value, '')
  assert.equal(batch.pushBatch.resultsReady, true)
  assert.ok(batch.pushBatch.items.every(item => item.status === 'failed' && !item.retryable && item.error.includes('不要重复上传')))
})

test('batch results keep the actual error when status has no stored failure detail', async () => {
  const detail = '魔盒暂不可用，请检查服务连接'
  const batch = batchWorkflow({
    executeCuttingDispatch: async () => { throw new Error(detail) },
    getCuttingDispatch: async id => ({
      document_id: id === 'd1' ? 'one' : 'two',
      version_id: 'v1',
      relative_path: id === 'd1' ? 'files/one.gen' : 'files/two.gen',
      machine_ip: '10.147.1.40', material: 'A0', thickness: 8, quantity: 1, status: 'ready', can_execute: true,
    }),
  })
  await batch.submitPushBatch()
  const item = batch.pushBatch.items[0]
  assert.equal(item.error, detail)
  assert.equal(item.retryable, true)
  await batch.checkBatchItem(item)
  assert.equal(item.error, detail)
})
