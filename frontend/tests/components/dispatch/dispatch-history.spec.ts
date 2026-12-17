import assert from 'node:assert/strict'
import { afterEach, onTestFinished, test } from 'vitest'
import { computed, effectScope, ref } from 'vue'
import type { CuttingDispatch } from '@/types/cutting'
import { useCuttingDispatchHistory } from '@/composables/useCuttingDispatchHistory'
import DispatchHistoryTable from '@/components/dispatch/DispatchHistoryTable.vue'
import { renderComponent } from '../../fixtures/vue-component-helpers.mjs'
import { deferred } from '../../fixtures/type-fixtures'
import { reportCache } from '@/api/reportCache'

const originalFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = originalFetch
  reportCache.invalidate('cutting')
})

function historyPagination() {
  const inputs = { pageActive: ref(true), operatingId: ref(''), pushBatch: { saving: false } }
  const scope = effectScope()
  onTestFinished(() => scope.stop())
  const state = scope.run(() => useCuttingDispatchHistory({ pageActive: inputs.pageActive, isBusy: () => Boolean(inputs.operatingId.value || inputs.pushBatch.saving) }))
  assert.ok(state)
  return { ...inputs, ...state, historyPageCount: computed(() => Math.max(1, Math.ceil(state.historyTotal.value / 10))) }
}

test('dispatch history renders file references, machine names, status and safe fallback values', async () => {
  const render = (histories: Partial<CuttingDispatch>[]) => renderComponent(DispatchHistoryTable, {
    histories, historyTotal: histories.length, historyPage: 1, historyPageSize: 10, loading: false,
    projectOptions: [{ project_id: 'P1', ship_no: 'SHIP-FALLBACK' }], machineName: () => '测试机床',
  })
  const item = { dispatch_id: 'task-1', project_id: 'P1', document_no: 'Z806C080A001.gen',
    quantity: 2, machine_ip: '192.0.2.1', status: 'failed', status_label: '派发失败',
    stage_label: '上传文件', last_error: '<script>unsafe</script>', created_at: '2026-10-28T08:00:00' }
  const html = await render([item])
  for (const value of ['SHIP-FALLBACK', '806C', item.document_no, '测试机床', '派发失败', 'task-1', '2026年10月28日']) assert.ok(html.includes(value), value)
  assert.ok(!html.includes('阶段'))
  assert.ok(!html.includes('<script>unsafe</script>'))
  assert.ok(html.includes('&lt;script&gt;unsafe&lt;/script&gt;'))
  assert.ok(!html.includes('取消指派'))
  const explicit = await render([{ ...item, ship_no: 'SHIP-EXPLICIT', segment_name: 'SEG-EXPLICIT', remote_task_id: 'remote-1', task_identifier: 'identifier-1' }])
  for (const value of ['SHIP-EXPLICIT', 'SEG-EXPLICIT', 'remote-1', 'identifier-1']) assert.ok(explicit.includes(value), value)
  assert.ok(html.includes('文件位置'))
  assert.ok(html.includes('未记录'))
  const location = '18600-2 / 船体 / 船体 / 410S / 板材 / Gen指令'
  const located = await render([{ ...item, file_location: location }])
  assert.ok(located.includes(location))
  assert.ok(located.includes(`title="${location}"`))
  const completed = await render([{...item,status:'sent',status_label:'已派发',processing_status:'completed',processing_finished_at:'2026-11-05T16:20:30+08:00',processing_finish_by:'20kW切割机(10.1.133.197)'}])
  assert.ok(completed.includes('已派发') && completed.includes('已完成'))
  assert.ok(completed.includes('加工完成时间：') && completed.includes('20kW切割机'))
  assert.ok((await render([])).includes('暂无数据'))
})

test('dispatch history pages through all records in ten-row pages independently of file selection', async () => {
  const calls: { page: number; size: number }[] = []
  globalThis.fetch = async (url) => {
    const query = new URL(String(url), 'http://localhost').searchParams
    const page = Number(query.get('page'))
    calls.push({ page, size: Number(query.get('page_size')) })
    const items = Array.from({ length: page === 3 ? 3 : 10 }, (_, index) => ({ dispatch_id: `${page}-${index}` }))
    return Response.json({ success: true, data: { items, total: 23, page } })
  }
  const history = historyPagination()
  await history.loadHistory()
  await history.changeHistoryPage(2)
  assert.equal(history.historyPage.value, 2)
  assert.equal(history.histories.value.length, 10)
  await history.changeHistoryPage(3)
  assert.equal(history.histories.value.length, 3)
  await history.changeHistoryPage(4)
  await history.loadHistory()
  assert.deepEqual(calls, [{ page: 1, size: 10 }, { page: 2, size: 10 }, { page: 3, size: 10 }, { page: 3, size: 10 }])
  assert.equal(history.historyPageCount.value, 3)
})

test('a failed history page keeps the displayed rows and page number instead of showing a false empty state', async () => {
  const history = historyPagination()
  globalThis.fetch = async () => Response.json({ success: true, data: { items: [{ dispatch_id: 'existing' }], total: 23, page: 1 } })
  await history.loadHistory()
  globalThis.fetch = async () => { throw new Error('网络中断') }
  await history.changeHistoryPage(2)
  assert.equal(history.historyPage.value, 1)
  assert.equal(history.histories.value[0].dispatch_id, 'existing')
  assert.equal(history.historyTotal.value, 23)
  assert.equal(history.historyError.value, '网络中断')
  assert.equal(history.historyLoading.value, false)
})

test('history retention cannot strand the user on an empty out-of-range page', async () => {
  const pages: number[] = []
  globalThis.fetch = async (url) => {
    const page = Number(new URL(String(url), 'http://localhost').searchParams.get('page'))
    pages.push(page)
    return Response.json({ success: true, data: { items: page === 1 ? [{ dispatch_id: 'remaining' }] : [], total: 1, page } })
  }
  const history = historyPagination()
  history.historyPage.value = 3
  await history.loadHistory()
  assert.deepEqual(pages, [3, 1])
  assert.equal(history.historyPage.value, 1)
  assert.equal(history.histories.value[0].dispatch_id, 'remaining')
})

test('aborted history requests cannot overwrite the page after leaving the view', async () => {
  const response = deferred<Response>()
  let requestSignal: AbortSignal | null | undefined
  globalThis.fetch = (url, options) => {
    if (String(url).includes('/requests/')) return Promise.resolve(Response.json({}))
    requestSignal = options?.signal
    return response.promise
  }
  const history = historyPagination()
  const controller = new AbortController()
  const pending = history.loadHistory({ signal: controller.signal })
  controller.abort()
  assert.equal(requestSignal?.aborted, true)
  response.resolve(Response.json({ success: true, data: { items: [{ dispatch_id: 'late' }], total: 1, page: 1 } }))
  await pending
  assert.equal(history.histories.value.length, 0)
  assert.equal(history.historyError.value, '')
  assert.equal(history.historyLoading.value, false)
})
