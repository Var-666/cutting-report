// @vitest-environment jsdom
import { expect, test, vi } from 'vitest'
import { ref } from 'vue'
import { useWorkshopConfirmation } from '@/composables/useWorkshopConfirmation'
import { resetDeviceContext, setDeviceCatalog } from '@/state/deviceContext'
import type { WorkshopTask, WorkshopResult } from '@/types/reports'

function task(task_id: string): WorkshopTask {
  return {
    task_id, project_code: null, ship_no: null, segment_name: null, program_no: task_id, cut_length: null,
    groove_length: null, work_time: null, remark: null, production_time: null, production_date: null,
    snapshot_revision: 3, confirmed_by_id: null, confirmed_by: null, confirmed_by_company_no: null, confirmed_at: null,
  }
}

test('跨页勾选后单项取消保留原清单，提交仅移除已确认的任务', async ({ onTestFinished }) => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  onTestFinished(resetDeviceContext)
  const [a, b, c] = ['A', 'B', 'C'].map(task)
  const result = ref<WorkshopResult>({
    report: null, analysis_source_version: 'v1', items: [a], total: 3, page: 1, page_size: 1, confirmed_count: 0, project_names: [],
    duration_distribution: [], status_distribution: [], worker_summaries: [], top_cut_length_tasks: [],
  })
  const sent: string[][] = []
  const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
    const ids = JSON.parse(String(init?.body)).task_ids
    sent.push(ids)
    return Response.json({ success: true, data: { items: ids.map((task_id: string) => ({ task_id, worker_name: '张三' })) } })
  })
  onTestFinished(() => { request.mockRestore() })
  const load = vi.fn(async () => {})
  const state = useWorkshopConfirmation({
    result, isWorker: ref(true), user: () => ({ user_id: '1', username: 'zhang', display_name: '张三', role: 'worker', active: true }),
    filters: { reportDate: '2026-12-20' }, error: ref(''), load,
  })
  onTestFinished(state.pauseFeedback)
  state.setTaskSelected(a, true)
  result.value.items = [b]
  result.value.page = 2
  state.setTaskSelected(b, true)
  result.value.items = [c]
  result.value.page = 3
  state.openSingleConfirmation(c)
  state.closeBatchConfirmation()
  state.openBatchConfirmation()
  expect(state.batchConfirmation.tasks.map(row => row.task_id)).toEqual(['A', 'B'])
  state.closeBatchConfirmation()
  state.openSingleConfirmation(c)
  await state.submitBatchConfirmation()
  expect(state.batchConfirmation.error).toBe('')
  expect([...state.selectedTasks.value.keys()]).toEqual(['A', 'B'])
  expect(load).toHaveBeenCalledWith(3, { silent: true, ensureReport: false })
  state.openSingleConfirmation(b)
  await state.submitBatchConfirmation()
  expect([...state.selectedTasks.value.keys()]).toEqual(['A'])
  expect(sent).toEqual([['C'], ['B']])
})

test('全选只处理当页待确认任务，跨页提交冲突后保留核对时的版本', async ({ onTestFinished }) => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  onTestFinished(resetDeviceContext)
  const result = ref<WorkshopResult>({
    report: null, analysis_source_version: 'v1', items: [task('A'), { ...task('B'), confirmed_by: '李四' }],
    total: 4, page: 1, page_size: 2, confirmed_count: 1, project_names: [],
    duration_distribution: [], status_distribution: [], worker_summaries: [], top_cut_length_tasks: [],
  })
  const load = vi.fn(async () => {})
  const state = useWorkshopConfirmation({
    result, isWorker: ref(true), user: () => ({ user_id: '1', username: 'zhang', display_name: '张三', role: 'worker', active: true }),
    filters: { reportDate: '2026-12-20' }, error: ref(''), load,
  })
  state.toggleVisibleTasks(true)
  expect(state.allVisibleTasksSelected.value).toBe(true)
  expect(state.selectedTaskCount.value).toBe(1)
  result.value.page = 2
  result.value.items = [task('C'), { ...task('D'), snapshot_revision: 7 }]
  expect(state.allVisibleTasksSelected.value).toBe(false)
  expect(state.someVisibleTasksSelected.value).toBe(false)
  state.toggleVisibleTasks(true)
  state.toggleVisibleTasks(false)
  expect([...state.selectedTasks.value.keys()]).toEqual(['A'])
  state.setTaskSelected(result.value.items[1], true)
  expect(state.someVisibleTasksSelected.value).toBe(true)
  state.openBatchConfirmation()
  const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ detail: '任务版本已变化，请重新核对' }, { status: 409 }))
  onTestFinished(() => { request.mockRestore() })
  await Promise.all([state.submitBatchConfirmation(), state.submitBatchConfirmation()])
  expect(request).toHaveBeenCalledTimes(1)
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    report_date: '2026-12-20', task_ids: ['A', 'D'], snapshot_revisions: { A: 3, D: 7 },
  })
  expect(state.batchDialogOpen.value).toBe(true)
  expect(state.batchConfirmation.error).toContain('重新核对')
  expect(state.batchConfirmation.tasks.map(row => row.task_id)).toEqual(['A', 'D'])
  expect([...state.selectedTasks.value.keys()]).toEqual(['A', 'D'])
  expect(load).not.toHaveBeenCalled()
  state.closeBatchConfirmation()
  state.reconcileVisibleTaskSelection([{ ...task('D'), snapshot_revision: 8 }])
  state.openBatchConfirmation()
  expect(state.batchConfirmation.tasks.map(row => row.snapshot_revision)).toEqual([3, 8])
})
