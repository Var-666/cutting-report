// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises } from '@vue/test-utils'
import { NSelect } from 'naive-ui'
import type { VueWrapper } from '@vue/test-utils'
import assert from 'node:assert/strict'
import { afterEach, expect, test, vi } from 'vitest'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import WorkshopView from '@/views/WorkshopView.vue'
import { stamp, response, report, linked, taskResult, open, openExport, getButton } from './workshop-refresh-fixtures'
import type { WorkshopRequest } from './workshop-refresh-fixtures'

enableAutoUnmount(afterEach)

function draftProject(wrapper: VueWrapper) {
  const select = wrapper.findAllComponents(NSelect).find(component => component.element.closest('label')?.textContent?.startsWith('工程号'))
  assert.ok(select)
  const option = select.props('options')?.find(option => option.label === '未查询工程')
  assert.ok(option)
  select.vm.$emit('update:value', option.value)
  return select
}

function lastQuery(calls: WorkshopRequest[]) {
  const request = calls.at(-1)
  assert.ok(request)
  return request.query
}

test('manager source refresh and retry use the applied filters and retain rows while pending or failed', async () => {
  let finish: (result: Response) => void = () => { throw new Error('No pending report request') }
  let first = true
  const { wrapper, calls } = await open('manager', ({ path }) => {
    expect(path).toBe('/api/v1/workshop/range')
    if (first) { first = false; return response(taskResult('首次结果', 2)) }
    return new Promise(resolve => { finish = resolve })
  })
  const project = draftProject(wrapper)
  await flushPromises()
  wrapper.getComponent(AnalysisPanel).vm.$emit('refresh-report')
  await flushPromises()
  expect(wrapper.text()).toContain('首次结果')
  expect(lastQuery(calls).get('refresh')).toBe('true')
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({
    task_id: 'task-8', project_name: '已查询工程', confirmation_status: 'confirmed', page: '2',
  })
  finish(response(taskResult('刷新结果', 2)))
  await flushPromises()
  expect(wrapper.text()).toContain('刷新结果')
  expect(project.props('options')?.find(option => option.value === project.props('value'))?.label).toBe('未查询工程')

  wrapper.getComponent(AnalysisPanel).vm.$emit('refresh-report')
  await flushPromises()
  finish(Response.json({ detail: '后台更新失败' }, { status: 500 }))
  await flushPromises()
  expect(wrapper.text()).toContain('后台更新失败')
  expect(wrapper.text()).toContain('刷新结果')
  await getButton(wrapper, '重新查询').trigger('click')
  await flushPromises()
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({
    task_id: 'task-8', project_name: '已查询工程', confirmation_status: 'confirmed', page: '2',
  })
  finish(response(taskResult('重试结果', 2)))
  await flushPromises()
  expect(wrapper.text()).toContain('重试结果')
})

test('manager updates the applied page from the report header', async () => {
  const { wrapper, calls } = await open('manager', () => response({
    ...taskResult('已应用结果', 2), meta: { report_data: { stale: true } },
  }))
  expect(wrapper.findAll('button').some(button => button.text() === '刷新')).toBe(false)
  await wrapper.get('form[aria-label="车间报表查询条件"]').trigger('submit')
  await flushPromises()
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({
    refresh: 'true', task_id: 'task-8', project_name: '已查询工程', confirmation_status: 'confirmed', page: '2',
  })
})

test('clearing task location drops only the linked task and keeps unsubmitted filters', async () => {
  const { wrapper, calls, router } = await open('manager', ({ query }) =>
    response(taskResult(query.has('task_id') ? '定位结果' : '区间结果', query.has('task_id') ? 2 : 1)))
  const project = draftProject(wrapper)
  await flushPromises()
  await getButton(wrapper, '清除任务定位').trigger('click')
  await flushPromises()
  expect(lastQuery(calls).has('task_id')).toBe(false)
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({
    project_name: '已查询工程', confirmation_status: 'confirmed', page: '1',
  })
  expect(router.currentRoute.value.query.task).toBeUndefined()
  expect(router.currentRoute.value.query.task_line).toBeUndefined()
  expect(project.props('options')?.find(option => option.value === project.props('value'))?.label).toBe('未查询工程')
  expect(wrapper.text()).toContain('区间结果')
  expect(wrapper.text()).not.toContain('清除任务定位')
})

test('manager snapshot polling cancels outstanding reads on navigation', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  let finish: (result: Response) => void = () => { throw new Error('No pending report request') }
  let first = true
  const { wrapper, calls, router } = await open('manager', () => {
    if (first) {
      first = false
      return response({ ...taskResult('旧统计', 2), meta: { report_data: { refreshing: true } } })
    }
    return new Promise(resolve => { finish = resolve })
  })
  expect(wrapper.text()).toContain('旧统计')
  await vi.advanceTimersByTimeAsync(5000)
  expect(calls).toHaveLength(2)
  await router.push('/other')
  expect(calls[1].signal?.aborted).toBe(true)
  finish(response(taskResult('迟到统计', 2)))
  await vi.advanceTimersByTimeAsync(5000)
  expect(calls).toHaveLength(2)
  expect(wrapper.text()).toContain('其他页面')
  expect(wrapper.text()).not.toContain('迟到统计')
})

test('manager pagination, export and analysis keep the last successful date scope through draft edits and failure', async () => {
  let finish: (result: Response) => void = () => { throw new Error('No pending report request') }
  let first = true
  const { wrapper, calls } = await open('manager', () => {
    if (first) { first = false; return response(taskResult('保留的记录', 2)) }
    return new Promise(resolve => { finish = resolve })
  })
  const controls = wrapper.getComponent(StandardReportQuery)
  controls.vm.$emit('update:startDate', '2026-09-22')
  controls.vm.$emit('update:endDate', '2026-09-25')
  await flushPromises()
  expect(controls.props('dateDirty')).toBe(true)
  expect(controls.find('[aria-label="图表类型"]').exists()).toBe(false)
  expect(controls.findAll('button[aria-haspopup="dialog"]').some(button => button.text() === '导出报表')).toBe(false)
  const exportDialog = await openExport(wrapper)
  await getButton(exportDialog, '下载 PDF').trigger('click')
  const exportRequest = wrapper.getComponent(WorkshopView).emitted('export')?.[0]
  expect(exportRequest).toEqual([expect.objectContaining({
    period_start: stamp, period_end: stamp, parameters: expect.objectContaining({ task_id: 'task-8' }),
  }), 'pdf'])
  controls.vm.$emit('submit')
  await flushPromises()
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({ start_date: '2026-09-22', end_date: '2026-09-25' })
  finish(Response.json({ detail: '数据源暂不可用' }, { status: 500 }))
  await flushPromises()
  expect(wrapper.text()).toContain('数据源暂不可用')
  expect(wrapper.text()).toContain('保留的记录')

  await wrapper.get('button[aria-label="第 1 页"]').trigger('click')
  await flushPromises()
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({ start_date: stamp, end_date: stamp, page: '1', task_id: 'task-8' })
  finish(response(taskResult('上一页的记录', 1)))
  await flushPromises()
  expect(wrapper.text()).toContain('上一页的记录')
  wrapper.getComponent(AnalysisPanel).vm.$emit('refresh-report')
  await flushPromises()
  expect(Object.fromEntries(lastQuery(calls))).toMatchObject({ start_date: stamp, end_date: stamp, task_id: 'task-8', refresh: 'true' })
  finish(response(taskResult('重新读取的记录', 1)))
  await flushPromises()
  expect(wrapper.text()).toContain('重新读取的记录')
})

test('manager returns to earlier filters using the browser cache', async () => {
  const { wrapper, calls } = await open('manager', ({ query }) =>
    response(taskResult(`记录 ${query.get('start_date')}`, Number(query.get('page')))))
  const controls = wrapper.getComponent(StandardReportQuery)
  async function applyDates(start: string, end: string) {
    controls.vm.$emit('update:startDate', start)
    controls.vm.$emit('update:endDate', end)
    await flushPromises()
    controls.vm.$emit('submit')
    await flushPromises()
  }
  await applyDates('2026-09-01', '2026-09-05')
  expect(lastQuery(calls).has('refresh')).toBe(false)
  await applyDates('2026-09-05', '2026-09-10')
  expect(lastQuery(calls).has('refresh')).toBe(false)
  expect(calls).toHaveLength(3)
  await applyDates('2026-09-01', '2026-09-05')
  expect(calls).toHaveLength(3)
  expect(wrapper.text()).toContain('记录 2026-09-01')
})

test('a chart choice preserves a failed task link and exports the previous successful scope', async () => {
  let first = true
  const pending: (WorkshopRequest & { resolve: (value: Response) => void })[] = []
  const { wrapper, router } = await open('manager', call => {
    if (first) { first = false; return response(taskResult('当前范围', 2)) }
    return new Promise(resolve => pending.push({ ...call, resolve }))
  })
  const next = { ...linked, start: '2026-08-30', end: '2026-08-31', project: '其他工程', task: 'T-8', page: '1' }
  await router.push({ query: next })
  await flushPromises()
  pending[0].resolve(Response.json({ detail: '数据源暂不可用' }, { status: 500 }))
  await flushPromises()
  const exportDialog = await openExport(wrapper)
  const chart = exportDialog.getComponent(NSelect)
  const line = chart.props('options')?.find(option => option.label === '折线图')
  assert.ok(line)
  chart.vm.$emit('update:value', line.value)
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ ...next, chart: 'line' })
  expect(pending).toHaveLength(1)
  await getButton(exportDialog, '导出 HTML').trigger('click')
  const exportRequest = wrapper.getComponent(WorkshopView).emitted('export')?.[0]
  expect(exportRequest).toEqual([expect.objectContaining({
    period_start: stamp, period_end: stamp, project_code: '已查询工程',
    parameters: expect.objectContaining({ task_id: 'task-8', chart_type: 'line' }),
  }), 'html'])
  await router.push({ query: { ...next, project: '新项目' } })
  await flushPromises()
  await router.push({ query: linked })
  await flushPromises()
  expect(pending[1].signal?.aborted).toBe(true)
  pending[1].resolve(response(taskResult('其他项目迟到的记录', 1)))
  await flushPromises()
  expect(wrapper.text()).not.toContain('其他项目迟到的记录')
  expect(wrapper.text()).toContain('当前范围')
})

test('the default manager report follows the current day and clears old tasks immediately after midnight', async () => {
  let first = true
  let finish: (result: Response) => void = () => { throw new Error('No pending report request') }
  const { wrapper, calls, router } = await open('manager', call => {
    expect(call.path).toBe('/api/v1/workshop/range')
    if (first) { first = false; return response(taskResult('昨天的任务')) }
    return new Promise(resolve => { finish = resolve })
  }, {})
  expect(calls.map(call => call.query.get('start_date'))).toEqual([stamp])
  expect(wrapper.text()).toContain('昨天的任务')
  await router.push('/other')
  vi.setSystemTime(new Date('2026-10-01T01:00:00Z'))
  await router.push('/workshop')
  await flushPromises()
  expect(wrapper.text()).not.toContain('昨天的任务')
  expect(lastQuery(calls).get('start_date')).toBe('2026-10-01')
  finish(response({ ...taskResult(''), items: [], total: 0,
    report: { ...report, period_start: '2026-10-01', period_end: '2026-10-01', item_count: 0 } }))
  await flushPromises()
  expect(wrapper.text()).toContain('当前条件下暂无任务')
})

test('the manager sees confirmed worker totals and task counts from the same period', async () => {
  const { wrapper } = await open('manager', () => response({
    ...taskResult('取样任务', 2),
    report: { ...report, item_count: 10, confirmed_count: 3, pending_count: 7, confirmation_rate: 30, project_count: 2 },
    worker_summaries: [{ worker_id: 'w1', worker_name: '张三', company_no: '10032', confirmed_task_count: 3,
      total_cut_length: 87.53, total_work_time_seconds: 3900, work_time_share: 42.64, last_confirmed_at: '2026-09-30T18:20:00+08:00' }],
  }))
  const overview = wrapper.get('[aria-label="车间任务概况"]')
  expect(overview.findAll('article').map(card => [
    card.get('.report-kpi-card__label').text(), card.get('p').text().replaceAll(' ', ''),
  ])).toEqual([['全部任务', '10项'], ['待确认', '7项'], ['已确认', '3项'], ['涉及工程', '2个'], ['确认率', '30.0%']])
  const summary = wrapper.findAll('section').find(section => section.find('h2').exists() && section.get('h2').text() === '工人工时汇总')
  assert.ok(summary)
  expect(summary.text()).toContain('按当前确认人统计，只包含已确认任务')
  expect(summary.findAll('tbody td').slice(1, 7).map(cell => cell.text())).toEqual(['10032', '张三', '3 项', '87.5 米', '01:05:00', '42.6%'])
})
