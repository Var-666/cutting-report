// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NCheckbox, NDialogProvider } from 'naive-ui'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import * as Vue from 'vue'
import { useWorkshopConfirmation } from '../src/composables/useWorkshopConfirmation.ts'
import { useWorkshopCorrection } from '../src/composables/useWorkshopCorrection.ts'
import { taskProductionDate } from '../src/api/reportDates.ts'
import { confirmWorkshopTasks } from '../src/api/cutting.ts'
import { reportCache } from '../src/api/reportCache'
import type { ConfirmTasksRequest, WorkshopResult, WorkshopTask } from '../src/api/generated/types.gen'
import AppDatePicker from '../src/components/AppDatePicker.vue'
import AppSelect from '../src/components/AppSelect.vue'
import WorkshopCorrectionDialog from '../src/components/workshop/WorkshopCorrectionDialog.vue'
import WorkshopView from '../src/views/WorkshopView.vue'
import { setupSoybeanComponents } from '../src/vendor/soybean-admin/components'
import { setDeviceCatalog, resetDeviceContext } from '../src/api/deviceContext.ts'
import { stubTableLayout } from './table-layout-fixture.mjs'
import { cuttingLine, deferred } from './type-fixtures'

enableAutoUnmount(afterEach)
beforeEach(() => setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] }))
const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch; reportCache.clear(); resetDeviceContext() })

function workshopTask(changes: Partial<WorkshopTask> = {}): WorkshopTask {
  return {
    task_id: 'A', project_code: null, ship_no: null, segment_name: null, program_no: null,
    cut_length: null, groove_length: null, work_time: null, remark: null, production_time: null,
    production_date: '2026-09-30', snapshot_revision: 0, confirmed_by_id: null, confirmed_by: null,
    confirmed_by_company_no: null, confirmed_at: null, ...changes,
  }
}
const operator = { user_id: 'me', username: 'worker', display_name: '工人甲', role: 'worker', active: true } as const

test('batch confirmation sends all selected task ids in one request', async () => {
  const calls: { url: string; options?: RequestInit }[] = []
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), options })
    return Response.json({ success: true, data: { confirmed_count: 2, items: [] } })
  }

  // A legacy JavaScript caller can omit the revisions argument.
  await Reflect.apply(confirmWorkshopTasks, undefined, [['task-1', 'task-2'], '2026-09-11'])

  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/v1/workshop/tasks/confirm?device_id=Cutter01')
  assert.equal(calls[0].options?.method, 'POST')
  assert.deepEqual(JSON.parse(String(calls[0].options?.body)), {
    report_date: '2026-09-11',
    task_ids: ['task-1', 'task-2'],
  })
})

test('task revisions accompany confirmation so a rebuilt scope cannot use an old review', async () => {
  const requests: ConfirmTasksRequest[] = []
  globalThis.fetch = async (_url, options) => {
    requests.push(JSON.parse(String(options?.body)))
    return Response.json({ success: true, data: { items: [] } })
  }
  await confirmWorkshopTasks(['A', 'B'], '2026-09-30', { A: 2, B: 1 })
  assert.deepEqual(requests[0].snapshot_revisions, { A: 2, B: 1 })
})

const response = (data: unknown) => Response.json({ success: true, data })

test('confirmation workflow retains selected revisions and keeps confirmed rows confirmed after a stale refresh', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  t.onTestFinished(() => { vi.useRealTimers() })
  const task = workshopTask({ snapshot_revision: 3 })
  const stalePage = (): WorkshopResult => ({
    items: [task], confirmed_count: 0, page: 2, total: 21, page_size: 20, report: null,
    project_names: [], worker_summaries: [], duration_distribution: [], status_distribution: [],
    top_cut_length_tasks: [], analysis_source_version: 'old',
  })
  const result = Vue.ref(stalePage())
  const calls: ConfirmTasksRequest[] = []
  const confirmation = deferred<Response>()
  globalThis.fetch = (_url, options) => {
    calls.push(JSON.parse(String(options?.body)))
    return confirmation.promise
  }
  const state = useWorkshopConfirmation({
    isWorker: Vue.ref(true), user: () => operator, result,
    filters: { reportDate: '2026-09-30' }, error: Vue.ref(''),
    load: async page => { assert.equal(page, 2); result.value = stalePage() },
  })
  state.setTaskSelected(task, true)
  state.openBatchConfirmation()
  const pending = state.submitBatchConfirmation()
  await state.submitBatchConfirmation()
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0].snapshot_revisions, { A: 3 })
  confirmation.resolve(response({ items: [{ task_id: 'A', worker_id: 'u1', worker_name: '工人甲', confirmed_at: '2026-09-30' }] }))
  await pending
  assert.equal(result.value.items[0].confirmed_by, '工人甲')
  assert.equal(result.value.confirmed_count, 1)
  assert.equal(state.selectedTasks.value.size, 0)
  assert.equal(state.batchConfirmation.visible, false)
  assert.equal(state.batchConfirmation.saving, false)
  assert.equal(state.confirmationFeedback.type, 'success')
  state.pauseFeedback()
})

test('correction workflow retains ownership checks, production date, reason rules and worker filtering', async t => {
  const calls: { url: string; body: unknown }[] = []
  const scope = Vue.effectScope()
  t.onTestFinished(() => scope.stop())
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), body: options.body && JSON.parse(String(options.body)) })
    return response({ items: String(url).includes('/users') ? [
      { user_id: 'old', role: 'worker', active: true },
      { user_id: 'new', role: 'worker', active: true, display_name: '工人乙' },
      { user_id: 'inactive', role: 'worker', active: false },
    ] : [] })
  }
  const worker = Vue.ref(true)
  let refreshed = 0
  const state = scope.run(() => useWorkshopCorrection({
    isWorker: worker, user: () => operator, filters: { reportDate: '2026-10-01' },
    rowDate: row => taskProductionDate(row, '2026-10-01'), showConfirmationFeedback() {}, refresh: async () => { refreshed++ },
  }))
  assert.ok(state)
  const row = workshopTask({ confirmed_by: '原工人', confirmed_by_id: 'old' })
  await state.openCorrection(row)
  assert.equal(state.correction.visible, false)
  assert.equal(calls.length, 0)
  worker.value = false
  await state.openCorrection(row)
  assert.ok(calls.some(call => call.url.includes('report_date=2026-09-30')))
  assert.deepEqual(state.availableWorkers.value.map(user => user.user_id), ['new'])
  state.selectCorrectionReason(state.visibleCorrectionReasonPresets.value[0])
  state.correction.action = 'reassign'
  await Vue.nextTick()
  assert.equal(state.correction.reason, '')
  state.correction.reason = '现场记录核对'
  await state.submitCorrection()
  assert.equal(state.correction.error, '请选择改派后的工人')
  assert.equal(calls.some(call => call.url.includes('/correct')), false)
  state.correction.workerId = 'new'
  await state.submitCorrection()
  assert.deepEqual(calls.at(-1)?.body, { report_date: '2026-09-30', action: 'reassign', worker_id: 'new', reason: '现场记录核对' })
  assert.equal(refreshed, 1)
  assert.equal(state.correction.visible, false)
})

test('correction dialog shows the task safely and lets the user select and edit a preset reason', async () => {
  const wrapper = mount(WorkshopCorrectionDialog, {
    props: {
      correction: {
        visible: true, saving: false, loading: false, row: workshopTask({ program_no: 'A<1>', confirmed_by: '工人甲' }),
        action: 'revoke', workerId: '', reason: '原因甲', workers: [], error: '请核对', audits: [],
      },
      isWorker: false, action: 'revoke', workerId: '', reason: '原因甲', availableWorkers: [], visibleCorrectionReasonPresets: ['原因甲', '原因乙'],
    },
    attachTo: document.body,
    global: { plugins: [{ install: setupSoybeanComponents }], components: { AppSelect }, stubs: { teleport: true } },
  })
  const presets = () => wrapper.findAllComponents(NButton).filter(button =>
    button.element.closest('[role="group"][aria-label="常用更正原因"]'))
  expect(presets().map(button => [button.text(), button.props('type')])).toEqual([['原因甲', 'primary'], ['原因乙', 'default']])
  expect(wrapper.get('[role="dialog"]').text()).toContain('A<1>')
  expect(wrapper.get('[role="alert"]').text()).toBe('请核对')
  await presets()[1].trigger('click')
  expect(wrapper.emitted('reason')).toEqual([['原因乙']])
  await wrapper.setProps({ reason: '原因乙' })
  expect(presets().map(button => button.props('type'))).toEqual(['default', 'primary'])
  await wrapper.get('textarea[name="correction_reason"]').setValue('现场核对')
  expect(wrapper.emitted('update:reason')).toEqual([['现场核对']])
})

test('worker can review several tasks before confirming once and blank fields remain missing', async () => {
  stubTableLayout()
  const stamp = '2026-09-30'
  const tasks = [
    { task_id: 'A', program_no: 'OP-027', project_code: null, ship_no: '  ', segment_name: '', production_date: stamp, snapshot_revision: 2 },
    { task_id: 'B', program_no: 'OP-028', project_code: 'CMYZ0170', ship_no: '非船', segment_name: '804C', production_date: stamp, snapshot_revision: 1 },
    { task_id: 'C', program_no: 'OP-029', confirmed_by: '其他工人', confirmed_by_id: 'u2', production_date: stamp },
  ]
  const user = { user_id: 'w1', username: 'w1', display_name: '当前工人', role: 'worker', active: true }
  const confirmations: ConfirmTasksRequest[] = []
  const day = { report_date: stamp, period_start: stamp, period_end: stamp, item_count: 3, confirmed_count: 1 }
  globalThis.fetch = async (input, init) => {
    const path = new URL(String(input), 'http://localhost').pathname
    if (path.endsWith('/cancel')) return response({})
    if (path === '/api/v1/workshop/latest-date') return response({ report_date: stamp })
    if (path === '/api/v1/workshop/reports') return response(day)
    if (path === '/api/v1/workshop/tasks') return response({ report: day, items: tasks, total: 3, page: 1,
      page_size: 10, project_names: [], confirmed_count: 1 })
    if (path === '/api/v1/workshop/tasks/confirm') {
      const payload: ConfirmTasksRequest = JSON.parse(String(init?.body))
      confirmations.push(payload)
      return response({ confirmed_count: 2, items: payload.task_ids.map(task_id => ({
        task_id, worker_id: user.user_id, worker_name: user.display_name, confirmed_at: '2026-09-30T08:00:00+08:00',
      })) })
    }
    throw new Error(`Unexpected request ${path}`)
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/worker/tasks', name: 'worker-tasks', component: WorkshopView, props: { user, mode: 'worker' } },
  ] })
  await router.push('/worker/tasks')
  const wrapper = mount({ render: () => Vue.h(NDialogProvider, {}, { default: () => Vue.h(RouterView) }) }, {
    attachTo: document.body,
    global: { plugins: [router, createPinia(), { install: setupSoybeanComponents }], components: { AppSelect, AppDatePicker }, stubs: { teleport: true } },
  })
  await flushPromises()
  const rows = wrapper.findAll('tbody tr')
  const first = rows.find(row => row.text().includes('OP-027'))
  const second = rows.find(row => row.text().includes('OP-028'))
  const closed = rows.find(row => row.text().includes('OP-029'))
  assert.ok(first && second && closed)
  expect(first.findAll('td').slice(2, 5).map(cell => cell.text())).toEqual(['--', '--', '--'])
  expect(second.findAll('td').slice(2, 5).map(cell => cell.text())).toEqual(['CMYZ0170', '非船', '804C'])
  expect(closed.getComponent(NCheckbox).props('disabled')).toBe(true)
  expect(wrapper.text()).not.toContain('更正日报源记录')
  await wrapper.get('[role="checkbox"][aria-label="全选当前页待确认任务"]').trigger('click')
  const review = wrapper.findAll('button').find(button => button.text() === '确认选中任务')
  assert.ok(review)
  await review.trigger('click')
  await flushPromises()
  const dialog = wrapper.get('[role="dialog"][aria-modal="true"]')
  expect(dialog.text()).toContain('确认以下任务由我完成')
  expect(dialog.text()).not.toContain('OP-029')
  expect(dialog.findAll('tbody tr')).toHaveLength(2)
  expect(dialog.findAll('tbody tr')[0].findAll('td').slice(1, 3).map(cell => cell.text())).toEqual(['--', '--'])
  expect(confirmations).toHaveLength(0)
  const confirm = dialog.findAll('button').find(button => button.text() === '确认这 2 项任务')
  assert.ok(confirm)
  await confirm.trigger('click')
  await flushPromises()
  expect(confirmations).toEqual([{
    report_date: '2026-09-30', task_ids: ['A', 'B'], snapshot_revisions: { A: 2, B: 1 },
  }])
  expect(wrapper.text()).toContain('撤销我的确认')
  expect(tasks[0]).toMatchObject({ project_code: null, ship_no: '  ', segment_name: '' })
})

test('closing a correction aborts both reads and stale workers cannot replace the next task', async t => {
  const scope = Vue.effectScope()
  t.onTestFinished(() => scope.stop())
  const old = deferred<Response>()
  const signals: AbortSignal[] = []
  globalThis.fetch = async (url, options) => {
    if (String(url).includes('/requests/')) return response({})
    if (signals.length < 2) {
      assert.ok(options?.signal)
      signals.push(options.signal)
      return (await old.promise).clone()
    }
    return response({ items: String(url).includes('/users') ? [{ user_id: 'new' }] : [] })
  }
  const state = scope.run(() => useWorkshopCorrection({
    isWorker: Vue.ref(false), user: () => operator, filters: { reportDate: '2026-10-01' },
    rowDate: () => '2026-10-01', showConfirmationFeedback() {}, refresh: async () => {},
  }))
  assert.ok(state)
  const prior = state.openCorrection(workshopTask({ confirmed_by: '甲' }))
  assert.equal(state.correction.loading, true)
  state.closeCorrection()
  assert.deepEqual(signals.map(signal => signal.aborted), [true, true])
  await state.openCorrection(workshopTask({ task_id: 'B', confirmed_by: '乙' }))
  old.resolve(response({ items: [{ user_id: 'old' }] }))
  await prior
  await flushPromises()
  assert.equal(state.correction.row?.task_id, 'B')
  assert.equal(state.correction.loading, false)
  assert.deepEqual(state.correction.workers.map(user => user.user_id), ['new'])
  assert.deepEqual(state.correction.audits, [])
})
