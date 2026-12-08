import assert from 'node:assert/strict'
import { afterEach, test } from 'vitest'
import { ref } from 'vue'
import type { CuttingFile, CuttingStatus } from '../src/types/cutting'
import { listCuttingFiles } from '../src/api/dispatch'
import { useCuttingFileBrowser } from '../src/composables/useCuttingFileBrowser'
import { cuttingFileKey as fileKey } from '../src/utils/cuttingDispatchBatch'
import { dispatchReady, selectableFile } from './dispatch-test-data'
import { deferred } from './type-fixtures'
import { reportCache } from '../src/api/reportCache'

const originalFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = originalFetch
  reportCache.invalidate('cutting:')
})

type FileQuery = Required<Pick<Parameters<typeof listCuttingFiles>[0], 'projectId' | 'catalogId' | 'keyword' | 'fileFormat' | 'page' | 'pageSize'>>
type FileResults = { items: CuttingFile[]; total?: number; page?: number }

function fileSelection(files: CuttingFile[] = [], { total = files.length, listFiles }: {
  total?: number
  listFiles?: (query: FileQuery, request?: RequestInit) => Promise<FileResults>
} = {}) {
  const notices: string[] = []
  const inputs = { pageActive: ref(true), systemStatus: ref<CuttingStatus | null>(dispatchReady), pushBatch: { saving: false } }
  if (listFiles) {
    globalThis.fetch = async (input, options) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/cancel')) return Response.json({})
      assert.equal(url.pathname, '/api/v1/cutting/files')
      const params = url.searchParams
      const data = await listFiles({
        projectId: params.get('project_id') ?? '', catalogId: params.get('catalog_id') ?? '',
        keyword: params.get('keyword') ?? '', fileFormat: params.get('file_format') ?? '',
        page: Number(params.get('page')), pageSize: Number(params.get('page_size')),
      }, options)
      return Response.json({ success: true, data })
    }
  }
  const state = useCuttingFileBrowser({
    ...inputs, isDispatching: () => inputs.pushBatch.saving, initialScope: { projectId: '' },
    rememberScope() {}, notice: ref(''), showNotice: text => notices.push(text),
  })
  state.rows.value = files
  state.total.value = total
  state.selectedProject.value = { project_id: 'P1', project_name: '项目一', ship_no: null }
  state.selectedCatalog.value = { catalog_id: 'C1', title: '目录一' }
  return { ...inputs, ...state, fileKey, notices }
}

test('file status refresh preserves selections and ignores stale responses after a folder switch', async () => {
  const original = selectableFile('original')
  const next = selectableFile('new-folder')
  const pending: { query: FileQuery; resolve: (result: FileResults) => void }[] = []
  const browser = fileSelection([original], { listFiles: query => query.catalogId === 'C2'
    ? Promise.resolve({ items: [next], total: 1, page: 1 })
    : new Promise(resolve => pending.push({ query, resolve })) })
  browser.appliedFileKeyword.value = '307C'
  browser.appliedFileFormat.value = '.gen'
  browser.page.value = 3
  browser.setFileSelected(original, true)
  const first = browser.refreshVisibleFileStatuses()
  await Promise.resolve()
  const status = { status: 'sent', status_label: '已派发', stage_label: '推送完成' }
  assert.deepEqual(pending[0].query, { projectId: 'P1', catalogId: 'C1', keyword: '307C', fileFormat: '.gen', page: 3, pageSize: 10 })
  pending[0].resolve({ items: [{ ...original, dispatch_status: status }] })
  await first
  assert.deepEqual(browser.rows.value[0].dispatch_status, status)
  assert.equal(browser.selectedFiles.value.has(fileKey(original)), true)
  const stale = browser.refreshVisibleFileStatuses()
  await Promise.resolve()
  assert.equal(pending.length, 2)
  await browser.selectCatalog({ catalog_id: 'C2', title: '新目录' })
  pending[1].resolve({ items: [{ ...next, dispatch_status: status }] })
  await stale
  assert.deepEqual(browser.rows.value, [next])
})

test('directory file results fetch ten rows per page with the applied filter', async () => {
  const files = Array.from({ length: 23 }, (_, index) => selectableFile(index))
  const calls: [number, number, string][] = []
  const selection = fileSelection([], { listFiles: async ({ page, pageSize, keyword }) => {
    calls.push([page, pageSize, keyword])
    return { items: files.slice((page - 1) * pageSize, page * pageSize), total: files.length }
  } })
  selection.fileKeyword.value = '装配'
  await selection.applyFileSearch()
  assert.equal(selection.rows.value.length, 10)
  await selection.changePage(2)
  assert.equal(selection.rows.value[0].document_id, '10')
  await selection.changePage(3)
  assert.equal(selection.rows.value.length, 3)
  assert.deepEqual(calls, [[1, 10, '装配'], [2, 10, '装配'], [3, 10, '装配']])
})

test('select-all includes nonstandard names and skips unavailable paths; clearing affects the loaded directory scope', async () => {
  const files = [selectableFile(1), selectableFile(2, 'custom-cutting.gen'), { ...selectableFile(3), path_available: false }]
  const selection = fileSelection(files)
  const otherPage = selectableFile(4)
  selection.selectedFiles.value.set(selection.fileKey(otherPage), otherPage)
  let event = true
  await selection.toggleCatalogFiles(event)
  assert.equal(selection.selectedFiles.value.size, 3)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(files[1])), true)
  assert.equal(selection.allCatalogFilesSelected.value, true)
  assert.equal(selection.someCatalogFilesSelected.value, false)
  event = false
  await selection.toggleCatalogFiles(event)
  assert.equal(selection.selectedFiles.value.size, 1)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(otherPage)), true)
})

test('a full selection on another page cannot leave a false checked header or row', async () => {
  const selection = fileSelection([selectableFile(101, 'custom-cutting.gen')])
  for (let i = 1; i <= 100; i += 1) selection.setFileSelected(selectableFile(i), true)
  assert.equal(selection.notices.length, 0, 'selecting exactly 100 files must not show a limit warning')
  const header = true
  await selection.toggleCatalogFiles(header)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.someCatalogFilesSelected.value, true)
  const row = true
  selection.setFileSelected(selection.rows.value[0], row)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(selection.rows.value[0])), false)
  assert.equal(selection.selectedFiles.value.size, 100)
  assert.ok(selection.notices.at(-1)?.includes('已达 100 项上限'))
})

test('select-all accepts exactly 100 files quietly and warns only for an extra file', async () => {
  const selection = fileSelection(Array.from({ length: 100 }, (_, i) => selectableFile(i)))
  const header = true
  await selection.toggleCatalogFiles(header)
  assert.equal(selection.selectedFiles.value.size, 100)
  assert.equal(selection.allCatalogFilesSelected.value, true)
  assert.equal(selection.notices.length, 0)
  const extra = true
  selection.setFileSelected(selectableFile(101), extra)
  assert.equal(selection.selectedFiles.value.size, 100)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(selectableFile(101))), false)
  assert.ok(selection.notices.at(-1)?.includes('已达 100 项上限'))
})

test('select-all shows partial state when only remaining capacity fits and preserves off-page selections', async () => {
  const selection = fileSelection([selectableFile(101), selectableFile(102, 'custom-cutting.gen'), selectableFile(103)])
  for (let i = 1; i <= 98; i += 1) selection.setFileSelected(selectableFile(i), true)
  const header = true
  await selection.toggleCatalogFiles(header)
  assert.equal(selection.selectedFiles.value.size, 100)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.someCatalogFilesSelected.value, true)
  await selection.toggleCatalogFiles(false)
  assert.equal(selection.selectedFiles.value.size, 98)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.someCatalogFilesSelected.value, true)
})

test('duplicate versions cannot leave false checkbox state or replace a previously selected version', async () => {
  const original = selectableFile(1)
  const changedVersion = { ...original, version_id: 'v2', normalized_path: 'files/1-v2.gen' }
  const selection = fileSelection([changedVersion])
  selection.setFileSelected(original, true)
  const header = true
  await selection.toggleCatalogFiles(header)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  const row = true
  selection.setFileSelected(changedVersion, row)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(selection.rows.value[0])), false)
  assert.equal(selection.selectedFiles.value.size, 1)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(original)), true)
  assert.ok(selection.notices.at(-1)?.includes('只能选择一个版本'))
})

test('directory select-all loads every page with the applied filter and stays selected after paging', async () => {
  const files = Array.from({ length: 42 }, (_, i) => selectableFile(i))
  const calls: FileQuery[] = []
  const selection = fileSelection(files.slice(40), { total: 42, listFiles: async (query) => {
    calls.push(query)
    return { items: files, total: 42 }
  } })
  selection.appliedFileKeyword.value = '307C'
  selection.appliedFileFormat.value = '.gen'
  const header = true
  await selection.toggleCatalogFiles(header)
  assert.equal(selection.selectedFiles.value.size, 42)
  assert.equal(selection.allCatalogFilesSelected.value, true)
  assert.deepEqual(calls, [{ projectId: 'P1', catalogId: 'C1', keyword: '307C', fileFormat: '.gen', page: 1, pageSize: 100 }])
  await selection.changePage(5)
  assert.equal(selection.rows.value[0].document_id, '40')
  assert.equal(selection.allCatalogFilesSelected.value, true)
  selection.setFileSelected(files[41], false)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.someCatalogFilesSelected.value, true)
  await selection.toggleCatalogFiles(true)
  assert.equal(selection.selectedFiles.value.size, 42)
  await selection.toggleCatalogFiles(false)
  assert.equal(selection.selectedFiles.value.size, 0)
  assert.equal(calls.length, 1)
})

test('directory select-all fetches beyond 100 rows, skips unavailable paths and duplicate versions, and reports the limit', async () => {
  const files = Array.from({ length: 103 }, (_, i) => selectableFile(i))
  files[1] = { ...files[0], version_id: 'v2' }
  files[2].path_available = false
  const pages: number[] = []
  const selection = fileSelection(files.slice(0, 20), { total: files.length, listFiles: async ({ page, pageSize }) => {
    pages.push(page)
    return { items: files.slice((page - 1) * pageSize, page * pageSize), total: files.length }
  } })
  const header = true
  await selection.toggleCatalogFiles(header)
  assert.deepEqual(pages, [1, 2])
  assert.equal(selection.selectedFiles.value.size, 100)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(files[1])), false)
  assert.equal(selection.selectedFiles.value.has(selection.fileKey(files[2])), false)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.someCatalogFilesSelected.value, true)
  assert.ok(selection.notices.at(-1)?.includes('另有 2 项'))
})

test('failed directory select-all preserves previous selections without committing partial pages', async () => {
  const files = Array.from({ length: 101 }, (_, i) => selectableFile(i))
  const selection = fileSelection(files.slice(0, 20), { total: files.length, listFiles: async ({ page }) => {
    if (page === 2) throw new Error('网络中断')
    return { items: files.slice(0, 100), total: files.length }
  } })
  selection.setFileSelected(files[0], true)
  const header = true
  const pending = selection.toggleCatalogFiles(header)
  assert.equal(selection.loading.value, true)
  await pending
  assert.equal(selection.loading.value, false)
  assert.equal(selection.selectedFiles.value.size, 1)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.someCatalogFilesSelected.value, true)
  assert.ok(selection.notices.at(-1)?.includes('全选失败：网络中断'))
})

test('clearing or switching directory during select-all discards late results and resets the scope', async () => {
  const result = deferred<FileResults>()
  let signal: AbortSignal | null | undefined
  const files = Array.from({ length: 42 }, (_, i) => selectableFile(i))
  const selection = fileSelection(files.slice(0, 20), { total: 42, listFiles: (_query, options) => {
    signal = options?.signal
    return result.promise
  } })
  const pending = selection.toggleCatalogFiles(true)
  await Promise.resolve()
  selection.clearSelectedFiles()
  selection.selectedCatalog.value = { catalog_id: 'C2', title: '新目录' }
  result.resolve({ items: files, total: 42 })
  await pending
  assert.equal(signal?.aborted, true)
  assert.equal(selection.selectedFiles.value.size, 0)
  assert.equal(selection.allCatalogFilesSelected.value, false)
  assert.equal(selection.loading.value, false)
})

test('empty and unavailable-only pages do not falsely indicate full directory selection', async () => {
  const empty = fileSelection([])
  const header = true
  await empty.toggleCatalogFiles(header)
  assert.equal(empty.allCatalogFilesSelected.value, false)
  assert.equal(empty.someCatalogFilesSelected.value, false)
  const unavailable = Array.from({ length: 10 }, (_, index) => ({
    ...selectableFile(index + 1), path_available: false,
  }))
  const available = selectableFile(11)
  const selection = fileSelection(unavailable, {
    total: 11, listFiles: async () => ({ items: [...unavailable, available], total: 11 }),
  })
  await selection.toggleCatalogFiles(true)
  assert.deepEqual([...selection.selectedFiles.value.keys()], [selection.fileKey(available)])
  assert.equal(selection.allCatalogFilesSelected.value, true)
})
