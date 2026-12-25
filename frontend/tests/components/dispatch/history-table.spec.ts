// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { useCuttingDispatchBatch } from '@/composables/useCuttingDispatchBatch'
import { useCuttingDispatchHistory } from '@/composables/useCuttingDispatchHistory'
import DispatchHistoryTable from '@/components/dispatch/DispatchHistoryTable.vue'
import type { CuttingDispatch } from '@/types/cutting'

function sentDispatch(): CuttingDispatch {
  return {
    dispatch_id: 'dispatch-1', document_id: 'doc', document_no: 'P404P100A001.gen',
    project_id: 'project', project_name: '新项目名称', ship_no: 'H2601', segment_name: '404P',
    catalog_id: null, catalog_title: null, version: null, version_id: null,
    relative_path: 'files/P404P100A001.gen', file_location: '原项目 / 船体 / 船体 / 404P / Gen指令',
    task_identifier: 'task-A', remote_task_id: 'remote-A', machine_ip: '192.0.2.1',
    material: null, thickness: null, quantity: 2, status: 'sent', status_label: '已派发',
    source_mode: 'demo', is_simulation: true, last_error: null, created_by_id: '1', created_by_name: '操作员',
    created_at: '2026-12-22T06:30:00Z', updated_at: '2026-12-22T07:00:00Z',
    sent_at: '2026-12-22T07:00:00Z', downloaded_at: null, download_id: null, file_size: null, file_sha256: null,
    stage: 'sent', stage_label: '已派发', processing_status: 'pending', processing_status_label: '未完成',
    attempt_count: 1, attempted_at: null, can_execute: false, can_cancel: false,
  }
}

async function renderHistory(histories: CuttingDispatch[]) {
  const view = mount(DispatchHistoryTable, { props: {
    histories,
    historyTotal: 12, historyPage: 1, historyPageSize: 10, loading: false, projectOptions: [], machineName: () => '切割机',
  } })
  await flushPromises()
  const headers = view.findAll('thead th').map(th => th.text())
  const rows = view.findAll('tbody tr').map(tr =>
    Object.fromEntries(tr.findAll('td').map((td, i) => [headers[i], td.text()])))
  return { view, headers, rows }
}

test('仅指派成功后显示目标机床和首次派发时间，撤销后保留成功记录', async () => {
  const item = sentDispatch()
  const { view, rows } = await renderHistory([
    { ...item, dispatch_id: 'ready', status: 'downloaded', status_label: '文件已就绪', sent_at: null, remote_task_id: null },
    { ...item, dispatch_id: 'upload', status: 'pushing', status_label: '正在推送', sent_at: null },
    { ...item, dispatch_id: 'failed', status: 'push_failed', status_label: '推送失败', sent_at: null },
    item,
    { ...item, dispatch_id: 'cancelled', status: 'cancelled', status_label: '已取消指派' },
  ])
  expect(rows.map(row => [row.目标机床, row.派发时间])).toEqual([
    ['—', '—'], ['—', '—'], ['—', '—'], ['切割机', '12-22 15:00'], ['切割机', '12-22 15:00'],
  ])
  view.unmount()
})

test('派发列表直接核对历史路径和两个标识，旧记录不推测路径或魔盒任务', async () => {
  const item = sentDispatch()
  const { view, headers, rows } = await renderHistory([
    item, { ...item, dispatch_id: 'dispatch-2', task_identifier: null, remote_task_id: null, file_location: null },
  ])
  expect(rows[0]).toMatchObject({ 文件位置: item.file_location, 任务标识: 'task-A', 魔盒UUID: 'remote-A' })
  expect(rows[1]).toMatchObject({ 文件位置: '未记录', 任务标识: 'dispatch-2', 魔盒UUID: '--' })
  expect(headers).not.toContain('数量')
  expect(headers).not.toContain('详情')
  const files = view.findAll('tbody button')
  expect(files.map(button => button.text())).toEqual([item.document_no, item.document_no])
  expect(files.every(button => button.attributes('aria-haspopup') === 'dialog')).toBe(true)
  await view.get('button[aria-label="下一页"]').trigger('click')
  expect(view.emitted('page')).toEqual([[2]])
  view.unmount()
})

test('派发历史使用服务端当前页和真实总数，末页不重复切片，加载时禁止继续翻页', async () => {
  const items = Array.from({ length: 23 }, (_, i) => ({ ...sentDispatch(), dispatch_id: String(i + 1) }))
  const view = mount(DispatchHistoryTable, { props: {
    histories: items.slice(0, 10), historyTotal: 23, historyPage: 1, historyPageSize: 10,
    loading: false, projectOptions: [], machineName: () => '切割机',
  } })
  const next = () => view.get<HTMLButtonElement>('button[aria-label="下一页"]')
  for (const page of [1, 2, 3]) {
    const start = (page - 1) * 10
    await view.setProps({ historyPage: page, histories: items.slice(start, start + 10), loading: false })
    const end = Math.min(start + 10, 23)
    expect(view.findAll('tbody tr')).toHaveLength(end - start)
    expect(view.text()).toContain(`第 ${start + 1}–${end} 条，共 23 条`)
    expect(view.findAll('button[aria-label="下一页"]')).toHaveLength(1)
    if (page < 3) {
      await next().trigger('click')
      await view.setProps({ loading: true })
    }
    expect(next().element.disabled).toBe(true)
  }
  expect(view.emitted('page')).toEqual([[2], [3]])
  view.unmount()
})

test('切换常用列不翻页，保留状态和时间，列宽按视图独立，并能核对隐藏的历史字段', async () => {
  const item = { ...sentDispatch(), processing_status: 'completed', processing_status_label: '已加工完成',
    processing_finished_at: '2026-12-22T09:00:00Z', processing_finish_by: '机床三', last_error: '之前连接超时' }
  const { view } = await renderHistory([item])
  const handle = () => view.get('[aria-label="调整文件名列宽"]')
  const width = () => Number(handle().attributes('aria-valuenow'))
  const initial = width()
  await handle().trigger('keydown', { key: 'ArrowRight' })
  expect(width()).toBe(initial + 16)
  const switchView = async (text: string) => {
    await view.findAll('button').find(button => button.text() === text)!.trigger('click')
    await flushPromises()
  }
  await switchView('常用列')
  expect(width()).toBe(initial)
  expect(view.findAll('col')).toHaveLength(6)
  expect(view.findAll('thead th').map(th => th.text())).toEqual(['船号', '文件名', '目标机床', '状态', '派发时间', '失败原因'])
  const cells = view.findAll('tbody td')
  expect(cells).toHaveLength(6)
  expect(cells.slice(0, 3).map(td => td.text())).toEqual(['H2601', item.document_no, '切割机'])
  const statuses = cells[3].findAll('[data-slot="badge"]')
  expect(statuses.map(badge => badge.text())).toEqual(['已派发', '已完成'])
  expect(statuses[1].attributes('title')).toContain('机床三')
  expect(cells.slice(4).map(td => td.text())).toEqual(['12-22 15:00', '之前连接超时'])
  await view.get('tbody button').trigger('click')
  await flushPromises()
  const detail = document.querySelector('[role="dialog"]')!
  for (const value of [item.file_location, 'task-A', 'remote-A', '机床三', '17:00', 'Asia/Shanghai']) {
    expect(detail.textContent).toContain(value)
  }
  detail.querySelector<HTMLButtonElement>('[data-slot="sheet-close"]')!.click()
  await flushPromises()
  await view.setProps({ histories: [], historyTotal: 0 })
  expect(view.get('tbody td').attributes('colspan')).toBe('6')
  await switchView('全部列')
  expect(view.get('tbody td').attributes('colspan')).toBe('10')
  expect(width()).toBe(initial + 16)
  await switchView('恢复列宽')
  expect(width()).toBe(initial)
  expect(view.emitted('page')).toBeUndefined()
  view.unmount()
})

test('派发历史首次失败不显示空结果，刷新失败保留上次记录并只重试读取', async () => {
  const { view } = await renderHistory([])
  await view.setProps({ error: '服务不可达' })
  expect(view.get('tbody [role="alert"]').text()).toContain('服务不可达')
  expect(view.text()).not.toContain('暂无派发记录')
  await view.setProps({ histories: [{ ...sentDispatch(), status: 'push_failed', stage: 'upload_unknown', sent_at: null }] })
  expect(view.get('[role="alert"]').text()).toContain('仍显示上次结果')
  expect(view.get('tbody').text()).toContain('待核对')
  expect(view.get('tbody').text()).not.toContain('切割机')
  await view.get('[role="alert"] button').trigger('click')
  expect(view.emitted('retry')).toEqual([[]])
  view.unmount()
})

test('派发历史翻页失败保留原页，重试仅请求失败页', async ({ onTestFinished }) => {
  const pages: number[] = []
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    const page = Number(new URL(String(url), 'http://localhost').searchParams.get('page'))
    pages.push(page)
    if (pages.length === 2) return Response.json({ detail: '读取失败' }, { status: 503 })
    return Response.json({ success: true, data: {
      page, page_size: 10, total: 23, items: Array.from({ length: page === 3 ? 3 : 10 },
        (_, i) => ({ ...sentDispatch(), dispatch_id: String((page - 1) * 10 + i + 1) })),
    } })
  })
  const scope = effectScope()
  onTestFinished(() => { scope.stop(); fetch.mockRestore() })
  const state = scope.run(() => useCuttingDispatchHistory({ pageActive: ref(true), isBusy: () => false }))!
  await state.loadHistory()
  await state.changeHistoryPage(2)
  expect(state.historyError.value).toContain('读取失败')
  expect(state.historyPage.value).toBe(1)
  expect(state.histories.value).toHaveLength(10)
  expect(state.histories.value[0].dispatch_id).toBe('1')
  await state.loadHistory()
  expect(pages).toEqual([1, 2, 2])
  expect(state.historyPage.value).toBe(2)
  expect(state.histories.value).toHaveLength(10)
  expect(state.histories.value[0].dispatch_id).toBe('11')
  await state.changeHistoryPage(3)
  expect(pages).toEqual([1, 2, 2, 3])
  expect(state.histories.value.map(row => row.dispatch_id)).toEqual(['21', '22', '23'])
  expect(state.historyError.value).toBe('')
})

test('历史详情只对可执行的任务开放重试，使用原任务且防止连点', async ({ onTestFinished }) => {
  const task = { ...sentDispatch(), segment_name: null, sent_at: null, is_simulation: false,
    status: 'push_failed', stage: 'assign_failed', can_execute: true, material: 'A0', thickness: 8 }
  const refresh = vi.fn(async () => {})
  const showNotice = vi.fn()
  const { retryHistoryItem } = useCuttingDispatchBatch({
    selectedFiles: ref(new Map()), clearSelectedFiles: vi.fn(), systemStatus: ref(null),
    dispatchForm: { machineIp: '192.0.2.99' }, operatingId: ref(''), loadHistory: refresh,
    refreshVisibleFileStatuses: vi.fn(), loadFiles: vi.fn(), showNotice,
  })
  const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ success: true, data: sentDispatch() }))
  const { view, rows } = await renderHistory([task])
  onTestFinished(() => { view.unmount(); fetch.mockRestore() })
  await view.setProps({ onRetryTask: retryHistoryItem })
  expect(rows[0].分段号).toBe('--')
  await view.get('tbody button').trigger('click')
  await flushPromises()
  const sheet = document.querySelector<HTMLElement>('[role="dialog"]')!
  expect(sheet.textContent).toContain(task.machine_ip)
  expect(sheet.textContent).toContain('A0')
  const retry = () => Array.from(sheet.querySelectorAll('button')).find(button => button.textContent?.includes('重试指派'))
  await view.setProps({ loading: true })
  expect(retry()?.disabled).toBe(true)
  await view.setProps({ loading: false })
  retry()!.click()
  retry()!.click()
  await flushPromises()
  expect(fetch).toHaveBeenCalledTimes(1)
  const [url, init] = fetch.mock.calls[0]
  expect(String(url)).toContain('/cutting/dispatches/dispatch-1/execute')
  expect(init?.method).toBe('POST')
  expect(init?.body).toBeUndefined()
  expect(refresh).toHaveBeenCalledOnce()
  await view.setProps({ histories: [{ ...task, stage: 'assign_unknown', can_execute: false }] })
  expect(retry()).toBeUndefined()
  await view.setProps({ histories: [sentDispatch()] })
  expect(retry()).toBeUndefined()
})
