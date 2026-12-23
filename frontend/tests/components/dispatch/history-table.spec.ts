// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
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
  expect(view.find('tbody button').exists()).toBe(false)
  await view.get('button[aria-label="下一页"]').trigger('click')
  expect(view.emitted('page')).toEqual([[2]])
  view.unmount()
})
