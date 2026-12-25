import assert from 'node:assert/strict'
import { useCuttingFileBrowser } from '@/composables/useCuttingFileBrowser'
import { afterEach, test, vi } from 'vitest'
import { useCuttingDispatchStatus } from '@/composables/useCuttingDispatchStatus'
import { ref } from 'vue'
import type { CuttingFile, CuttingStatus } from '@/types/cutting'
import type { DispatchBatchCreateRequest } from '@/api/generated/types.gen'
import { useCuttingDispatchBatch } from '@/composables/useCuttingDispatchBatch'
import { cuttingFileKey } from '@/utils/cuttingDispatchBatch'
import { reportCache } from '@/api/reportCache'
import { listCuttingProjects, listCuttingCatalogs, listCuttingFiles } from '@/api/dispatch'

function cuttingFile(id: string, name: string): CuttingFile {
  return {
    document_id: id, version_id: 'v1', version: 'V1', normalized_path: `files/${name}`, document_no: name,
    pbs_info: null, operator: null, operator_job_no: null, operate_time: null, physical_version_no: null,
    physical_file_name: name, physical_file_date: null, physical_file_operator: null,
    physical_file_operator_job_no: null, physical_version_code: null, status: 'ready',
    status_label: '可派发', path_available: true, path_error: null,
  }
}

const dispatchReady: CuttingStatus = {
  can_push: true, can_download: true, can_query: true, safe_mode: false,
  pdm: { mode: 'sqlserver', enabled: true, label: 'PDM' },
  file_source: { mode: 'sqlserver', enabled: true, label: 'PDM', message: '' },
  file_server: { host: 'files.example.test', physical_root: null },
  magic_box: { configured: true, implemented: true, machine_ips: ['192.0.2.10', '192.0.2.11'] },
}

function selectableFile(id: string | number, documentNo = 'S806C080A001.gen'): CuttingFile {
  return { ...cuttingFile(String(id), documentNo), normalized_path: `files/${id}.gen` }
}

const originalFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = originalFetch
  reportCache.invalidate('cutting')
})

type BatchEndpoints = {
  executeCuttingDispatch?: (id: string) => Promise<unknown>
  getCuttingDispatch?: (id: string) => Promise<unknown>
}

function batchWorkflow(api: BatchEndpoints = {}) {
  const calls = { create: [] as DispatchBatchCreateRequest[], execute: [] as string[], bodies: [] as unknown[] }
  const inputs = {
    selectedFiles: ref(new Map(['one', 'two'].map(id => {
      const file = selectableFile(id)
      return [cuttingFileKey(file), file]
    }))),
    dispatchForm: { machineIp: '192.0.2.10' }, systemStatus: ref<CuttingStatus | null>(dispatchReady), operatingId: ref(''),
    clearSelectedFiles: () => { inputs.selectedFiles.value = new Map() },
    loadHistory: async () => {  }, refreshVisibleFileStatuses: async () => {  },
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
      calls.bodies.push(options.body)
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

test('重复浏览项目和目录时复用缓存，文件列表每次取最新版本', async () => {
  const calls: string[] = []
  globalThis.fetch = async input => {
    const { pathname } = new URL(String(input), 'http://localhost')
    calls.push(pathname)
    const data = pathname.endsWith('/catalogs') ? { tree: [] } : { items: [] }
    return Response.json({ success: true, data })
  }
  for (let i = 0; i < 2; i++) {
    await listCuttingProjects()
    await listCuttingCatalogs('P1')
    await listCuttingFiles({ projectId: 'P1', catalogId: 'C1' })
  }
  assert.deepEqual(calls, ['projects', 'catalogs', 'files', 'files'].map(path => `/api/v1/cutting/${path}`))
})

test('tank files submit with manual parameters and keep their independent dispatch reference', async () => {
  const batch = batchWorkflow()
  batch.closePushBatch()
  batch.inputs.selectedFiles.value = new Map([['manual', selectableFile('manual', 'GTBB008X7NI901.gen')]])
  batch.openPushBatch()
  Object.assign(batch.pushBatch.items[0], { segmentName: '806C', material: 'A0', thickness: 8 })
  await batch.submitPushBatch()
  assert.deepEqual(batch.calls.create[0], { machine_ip: '192.0.2.10', items: [{
    document_id: 'manual', document_no: 'GTBB008X7NI901.gen', version_id: 'v1', file_path: 'files/manual.gen',
    segment_name: '806C', material: 'A0', thickness: 8, quantity: 1,
  }] })
})

test('changing recognized parameters sends the entered thickness without a separate confirmation', async () => {
  const batch = batchWorkflow()
  const item = batch.pushBatch.items[0]
  item.thickness = 9
  await batch.submitPushBatch()
  assert.equal(batch.calls.create[0].items[0].thickness, 9)
})

test('double submission creates one batch and sends files sequentially', async () => {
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
  assert.deepEqual(batch.pushBatch.items.map(item => item.status), ['sent', 'sent'])
})

test('batch composable validates before creating tasks and preserves an uncertain execution for explicit status checking', async () => {
  const batch = batchWorkflow({ executeCuttingDispatch: async () => { throw new Error('连接中断') } })
  batch.pushBatch.items[1].quantity = 0
  batch.pushBatch.items[0].thickness = -1
  await batch.submitPushBatch()
  assert.equal(batch.calls.create.length, 0)
  assert.equal(batch.invalidBatchCount.value, 2)
  batch.pushBatch.items[1].quantity = 1
  assert.ok(batch.pushBatch.error)
  batch.pushBatch.items[0].thickness = ''
  await batch.submitPushBatch()
  assert.equal(batch.calls.create.length, 1)
  assert.equal(batch.pushBatch.saving, false)
  assert.equal(batch.inputs.operatingId.value, '')
  assert.equal(batch.pushBatch.resultsReady, true)
  assert.deepEqual(batch.calls.execute, ['d1', 'd2'])
  assert.ok(batch.pushBatch.items.every(item => item.status === 'failed' && !item.retryable && item.error.includes('不要重复上传')))
})

test('batch results keep the actual error when status has no stored failure detail', async () => {
  const detail = '魔盒暂不可用，请检查服务连接'
  const batch = batchWorkflow({
    executeCuttingDispatch: async () => { throw new Error(detail) },
    getCuttingDispatch: async id => ({
      document_id: id === 'd1' ? 'one' : 'two', document_no: 'S806C080A001.gen',
      version_id: 'v1',
      relative_path: id === 'd1' ? 'files/one.gen' : 'files/two.gen',
      machine_ip: '192.0.2.10', material: 'A0', thickness: 8, quantity: 1, status: 'ready', can_execute: true,
    }),
  })
  await batch.submitPushBatch()
  const item = batch.pushBatch.items[0]
  assert.equal(item.error, detail)
  assert.equal(item.retryable, true)
  await batch.checkBatchItem(item)
  assert.equal(item.error, detail)
})

test('单项派发和临时移除都不覆盖原勾选，只剔除已成功的文件', async () => {
  const batch = batchWorkflow()
  const ids = () => [...batch.inputs.selectedFiles.value.values()].map(file => file.document_id)
  batch.removePushBatchItem(batch.pushBatch.items[0])
  batch.closePushBatch()
  assert.deepEqual(ids(), ['one', 'two'])
  batch.openPushBatch([selectableFile('three')])
  batch.closePushBatch()
  assert.deepEqual(ids(), ['one', 'two'])
  batch.openPushBatch([selectableFile('two')])
  await batch.submitPushBatch()
  assert.deepEqual(batch.calls.create[0].items.map(item => item.document_id), ['two'])
  assert.deepEqual(ids(), ['one'])
})

test('部分失败保留未成功文件的勾选与错误原因', async () => {
  const batch = batchWorkflow({
    executeCuttingDispatch: async id => { if (id === 'd2') throw new Error('未收到结果') },
    getCuttingDispatch: async () => ({
      document_id: 'two', document_no: 'S806C080A001.gen', version_id: 'v1', relative_path: 'files/two.gen',
      machine_ip: '192.0.2.10', material: 'A0', thickness: 8, quantity: 1, status: 'ready', can_execute: true,
    }),
  })
  await batch.submitPushBatch()
  assert.deepEqual([...batch.inputs.selectedFiles.value.values()].map(file => file.document_id), ['two'])
  assert.equal(batch.pushBatch.items[1].retryable, true)
  assert.equal(batch.pushBatch.items[1].error, '未收到结果')
})

test('同名机床按新旧完整 IP 显示功率，按当前选中的地址派发', async () => {
  const state = useCuttingDispatchStatus({ pageActive: ref(true), showNotice: vi.fn() })
  const ips = ['192.168.1.80', '192.168.1.10', '192.168.1.40']
  state.machines.value = ips.map(machine_ip => ({
    machine_ip, server_name: 'DESKTOP-U8LDJT5', configured: true, online: true,
  }))
  const names = ['40kW 切割机', '20kW 切割机', '30kW 切割机']
  assert.deepEqual(ips.map(state.machineName), names)
  assert.deepEqual(['10.147.1.85', '10.147.1.40', '10.147.1.38'].map(state.machineName), names)

  const batch = batchWorkflow()
  batch.inputs.dispatchForm.machineIp = ips.find(ip => state.machineName(ip) === '30kW 切割机')!
  await batch.submitPushBatch()
  assert.equal(batch.calls.create[0].machine_ip, '192.168.1.40')
})

test('机床白名单仅一台时才预选，多台时即使状态请求失败也不默认选第一台', async ({ onTestFinished }) => {
  vi.stubGlobal('window', globalThis)
  onTestFinished(() => { vi.unstubAllGlobals() })
  const notice = vi.fn()
  const state = useCuttingDispatchStatus({ pageActive: ref(true), showNotice: notice })
  let ips = ['192.0.2.11']
  let offline = false
  globalThis.fetch = async input => {
    if (String(input).includes('/cutting/status')) return Response.json({ success: true, data: dispatchReady })
    if (offline) throw new Error('读取失败')
    return Response.json({ success: true, data: { items: ips.map(machine_ip => ({ machine_ip, online: true })) } })
  }
  await state.loadRuntimeStatus()
  assert.equal(state.dispatchForm.machineIp, '192.0.2.11')
  ips = ['192.0.2.10', '192.0.2.11']
  await state.loadRuntimeStatus()
  assert.equal(state.dispatchForm.machineIp, '')
  ips.reverse()
  await state.loadRuntimeStatus()
  assert.equal(state.dispatchForm.machineIp, '')
  offline = true
  await state.loadRuntimeStatus()
  assert.equal(state.dispatchForm.machineIp, '')
  assert.equal(state.machines.value.length, 2)
  assert.equal(notice.mock.calls.length, 1)
})

test('机床在线查询超时后解除等待并保留白名单，不能沿用旧目标', async ({ onTestFinished }) => {
  vi.useFakeTimers()
  vi.stubGlobal('window', globalThis)
  onTestFinished(() => { vi.useRealTimers(); vi.unstubAllGlobals() })
  const state = useCuttingDispatchStatus({ pageActive: ref(true), showNotice: vi.fn() })
  state.dispatchForm.machineIp = '192.0.2.99'
  globalThis.fetch = async (input, init) => {
    if (String(input).includes('/cutting/machines')) return new Promise<Response>((_, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('Timeout', 'AbortError')))
    })
    return Response.json({ success: true, data: dispatchReady })
  }
  const pending = state.loadRuntimeStatus()
  await vi.advanceTimersByTimeAsync(30000)
  await pending
  assert.equal(state.statusLoading.value, false)
  assert.deepEqual(state.machines.value.map(m => m.machine_ip), dispatchReady.magic_box.machine_ips)
  assert.equal(state.dispatchForm.machineIp, '')
})

test.each(['404P', ''])('重试使用原任务及原加工参数，文件或机床不符时停止 [%s]', async segment => {
  const saved = {
    document_id: 'one', document_no: 'S806C080A001.gen', version_id: 'v1', relative_path: 'files/one.gen', machine_ip: '192.0.2.10',
    material: 'B', thickness: 12, quantity: 3, segment_name: segment || null, remote_task_id: 'remote',
    status: 'push_failed', stage: 'assign_failed', can_execute: true,
  }
  const batch = batchWorkflow({ getCuttingDispatch: async () => saved })
  const item = batch.pushBatch.items[0]
  Object.assign(item, { status: 'duplicate', dispatchId: 'old', segmentName: '405P' })
  for (const key of ['machine_ip', 'document_id', 'document_no', 'version_id', 'relative_path'] as const) {
    const original = saved[key]
    saved[key] = 'changed'
    await batch.retryBatchItem(item)
    assert.deepEqual(batch.calls.execute, [])
    saved[key] = original
  }
  await batch.retryBatchItem(item)
  assert.deepEqual(batch.calls.create, [])
  assert.deepEqual(batch.calls.execute, ['old'])
  assert.deepEqual(batch.calls.bodies, [undefined])
  assert.deepEqual([item.segmentName, item.material, item.thickness, item.quantity], [segment, 'B', 12, 3])
})

test('skip invalid rows without shifting file results or retrying invalid parameters', async () => {
  const batch = batchWorkflow()
  const [bad, good] = batch.pushBatch.items
  bad.thickness = -1
  await batch.submitPushBatch()
  assert.deepEqual(batch.calls.create[0].items.map(i => i.document_id), ['two'])
  assert.equal(good.status, 'sent')
  assert.equal(bad.status, 'failed')
  assert.ok(bad.error)
  assert.equal(batch.inputs.selectedFiles.value.size, 1)
  await batch.retryBatchItem(bad)
  assert.equal(batch.calls.create.length, 1)
  assert.deepEqual(batch.calls.execute, ['d1'])
})

async function directory(files: CuttingFile[]) {
  const showNotice = vi.fn()
  globalThis.fetch = async input => {
    const params = new URL(String(input), 'http://localhost').searchParams
    const size = Number(params.get('page_size'))
    const offset = (Number(params.get('page')) - 1) * size
    return Response.json({ success: true, data: { items: files.slice(offset, offset + size), total: files.length } })
  }
  const browser = useCuttingFileBrowser({
    pageActive: ref(true), systemStatus: ref(dispatchReady), isDispatching: () => false,
    initialScope: { projectId: 'p' }, rememberScope: vi.fn(), notice: ref(''), showNotice,
  })
  browser.selectedProject.value = { project_id: 'p', project_name: '船体', ship_no: null }
  await browser.selectCatalog({ catalog_id: 'd', title: '目录' })
  assert.equal(browser.rows.value.length, 10)
  return { ...browser, showNotice }
}

test.each([99, 100, 101])('目录共 %i 项时全选跨页，核对清单与实际提交逐项一致', async count => {
  const files = Array.from({ length: count }, (_, i) => selectableFile(i + 1))
  const browser = await directory(files)
  browser.setFileSelected(browser.rows.value[0], true)
  await browser.changePage(2)
  await browser.toggleCatalogFiles(true)
  await browser.changePage(Math.ceil(count / 10))
  assert.equal(browser.rows.value.at(-1)?.document_id, String(count))
  assert.equal(browser.allCatalogFilesSelected.value, count <= 100)
  assert.equal(browser.someCatalogFilesSelected.value, count > 100)
  assert.equal(browser.showNotice.mock.calls.length, count > 100 ? 1 : 0)
  const expected = files.slice(0, 100).map(f => [f.document_id, f.version_id, f.normalized_path])
  const batch = batchWorkflow()
  batch.closePushBatch()
  batch.inputs.selectedFiles.value = browser.selectedFiles.value
  batch.openPushBatch()
  assert.deepEqual(batch.pushBatch.items.map(i => [i.documentId, i.versionId, i.filePath]), expected)
  await batch.submitPushBatch()
  assert.equal(batch.calls.create.length, 1)
  assert.deepEqual(batch.calls.create[0].items.map(i => [i.document_id, i.version_id, i.file_path]), expected)
  assert.equal(new Set(batch.calls.execute).size, expected.length)
  assert.equal(batch.calls.execute.length, expected.length)
  await browser.toggleCatalogFiles(false)
  assert.equal(browser.selectedFiles.value.size, 0)
})

test('全选不替换已选的旧版本，重新查询后排除无路径和重复版本', async () => {
  const files = Array.from({ length: 11 }, (_, i) => selectableFile(i + 1))
  const browser = await directory(files)
  browser.setFileSelected(browser.rows.value[0], true)
  files[0] = { ...files[0], version_id: 'v2', version: 'V2' }
  await browser.toggleCatalogFiles(true)
  assert.equal(browser.selectedFiles.value.size, 1)
  assert.equal([...browser.selectedFiles.value.values()][0].version_id, 'v1')
  assert.match(browser.showNotice.mock.calls[0][0], /清单已更新/)
  files[9] = { ...files[9], path_available: false }
  files[10] = { ...files[0], version_id: 'v3' }
  await browser.applyFileSearch()
  assert.equal(browser.selectedFiles.value.size, 0)
  await browser.toggleCatalogFiles(true)
  assert.deepEqual([...browser.selectedFiles.value.keys()], files.slice(0, 9).map(cuttingFileKey))
})
