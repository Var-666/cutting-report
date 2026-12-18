// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import { effectScope, shallowRef } from 'vue'
import { weldingReportSource } from '@/api/welding'
import { useReportSeries } from '@/composables/useReportSeries'
import type { WeldingQuery } from '@/types/welding'
import ReportPeriodPicker from '@/components/reports/ReportPeriodPicker.vue'
import { deferred } from '../../fixtures/type-fixtures'
import { createReport, data, dates, getWeeklyReport, getWeldingMonths, getWeldingWorkpieces, getReportStatus, open, pendingData } from './welding-workflow-fixtures'

test('replaces a retained snapshot in a background read without submitting filter drafts', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => pendingData(query, '当前快照'))
    .mockImplementationOnce(async (_kind, query) => data(query, '后台完成', { total: 36 }))
  const page = await open({ ...dates, device_no: '1' })
  expect(page.wrapper.text()).toContain('设备 1')
  expect(page.wrapper.get('.welding-results').find('.report-trend-panel__activity').exists()).toBe(false)
  expect(page.wrapper.get('.welding-results .app-report-table').attributes('aria-busy')).toBe('false')
  await page.select('设备', 2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingWorkpieces.mock.lastCall).toEqual(['workpieces', expect.objectContaining({ device_no: 1 }), expect.any(AbortSignal), { lineId: 'weld-a', refresh: false }])
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  expect(page.wrapper.text()).toContain('36 件工件')
  const control = page.wrapper.findAllComponents({ name: 'AppSelect' }).find(component => component.find('[aria-label="设备"]').exists())
  expect(control?.props('modelValue')).toBe(2)
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(2)
})

test('a new filter cancels the old snapshot poll and ignores its late result', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const oldReply = deferred<ReturnType<typeof data>>()
  let oldQuery: WeldingQuery | undefined
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => pendingData(query, '旧快照'))
    .mockImplementationOnce((_kind, query) => (oldQuery = query, oldReply.promise))
    .mockImplementationOnce(async (_kind, query) => pendingData(query, '新范围快照'))
    .mockImplementationOnce(async (_kind, query) => data(query, '新范围完成'))
  const page = await open()
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('旧快照')
  await vi.advanceTimersByTimeAsync(5000)
  const oldSignal = getWeldingWorkpieces.mock.lastCall?.[2]
  await page.select('设备', 0)
  await page.submit()
  expect(oldSignal?.aborted).toBe(true)
  if (!oldQuery) throw new Error('Old snapshot was not requested')
  oldReply.resolve(data(oldQuery, '迟到的快照'))
  await flushPromises()
  expect(page.wrapper.text()).not.toContain('迟到的快照')
  expect(getWeldingWorkpieces.mock.lastCall?.[1].device_no).toBe(0)
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('新范围完成')
  expect(page.wrapper.get('.welding-results').text()).not.toContain('正在更新')
})

test('each welding filter gets its own 75 snapshot checks and stops at the cap', async ({ onTestFinished }) => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => pendingData(query, '待更新'))
  const scope = effectScope()
  onTestFinished(() => scope.stop())
  const filter = shallowRef<WeldingQuery>(dates)
  const report = scope.run(() => useReportSeries(
    () => weldingReportSource('workpieces', filter.value, 'weld-a'), () => 0, () => true,
  ))!
  await flushPromises()
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(2)
  filter.value = { ...dates, device_no: 0 }
  await flushPromises()
  await vi.advanceTimersByTimeAsync(74 * 5000)
  expect(report.error.value).toBe('')
  await vi.advanceTimersByTimeAsync(5000)
  const polls = getWeldingWorkpieces.mock.calls.filter(([, query, , context]) => query.device_no === 0 && !context.refresh).slice(1)
  expect(polls).toHaveLength(75)
  expect(report.loading.value).toBe(false)
  expect(report.error.value).toBe('报表更新超时，请重试。')
  await vi.advanceTimersByTimeAsync(2 * 5000)
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(78)
})

test('draft filters are visible beside the applied query and failures leave the applied scope for exports', async () => {
  const page = await open({ ...dates, device_no: '1' })
  expect(page.wrapper.get('h1').text()).toBe('weld-a生产报表')
  expect(page.button('更新报表')).toBeDefined()
  await page.select('设备', 2)
  expect(page.wrapper.get('.standard-report-query__pending[role="status"]').text()).toBe('筛选条件已修改，仍显示上次结果（2026年09月01日 至 2026年09月02日 · 设备 1 · 全部项目）')
  expect(page.button('应用筛选')).toBeDefined()
  const failedReply = deferred<unknown>()
  getWeldingWorkpieces.mockImplementationOnce(() => failedReply.promise)
  await page.submit()
  expect(page.wrapper.text()).toContain('设备 1')
  expect(page.router.currentRoute.value.query.device_no).toBe('1')
  failedReply.reject(new Error('来源暂不可用'))
  await flushPromises()
  expect(page.wrapper.get('[role="alert"]').text()).toContain('来源暂不可用')
  expect(page.wrapper.text()).toContain('设备 1')
  expect(getWeldingWorkpieces.mock.lastCall?.[3]).toMatchObject({ lineId: 'weld-a', refresh: false })
  createReport.mockResolvedValue({ report_id: 'welding-job', status: 'pending' })
  getReportStatus.mockReturnValueOnce({ report_id: 'welding-job', report_type: 'welding', status: 'completed' })
  await page.export('html')
  expect(createReport).toHaveBeenCalledWith({
    report_type: 'welding', report_date: dates.start, period_start: dates.start, period_end: dates.end,
    parameters: { device_no: 1, anomalies_only: false, sort_by: 'time', descending: true },
  }, 'weld-a')
})

test('the daily view invalidates impossible date drafts, deduplicates an active submit and still allows explicit refresh', async () => {
  const page = await open()
  const range = page.wrapper.getComponent(ReportPeriodPicker)
  for (const [start, end] of [
    ['', dates.end], [dates.start, ''], ['2026-02-30', dates.end],
    ['2026-10-27', '2026-10-26'], ['2025-01-01', '2026-10-26'],
  ]) {
    range.vm.$emit('update:startDate', start)
    range.vm.$emit('update:endDate', end)
    await page.submit()
    expect(page.wrapper.text()).toContain('请选择有效日期区间')
    expect(getWeldingWorkpieces).toHaveBeenCalledOnce()
  }
  range.vm.$emit('update:startDate', dates.start)
  range.vm.$emit('update:endDate', dates.end)
  const pending: { query: WeldingQuery; signal: AbortSignal | null | undefined; resolve: (reply: unknown) => void }[] = []
  getWeldingWorkpieces.mockImplementationOnce((_kind, query, signal) => new Promise(resolve => pending.push({ query, signal, resolve })))
  await page.submit()
  await page.submit()
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(2)
  expect(pending[0].signal?.aborted).toBe(false)
  expect(page.wrapper.get('.welding-results').text()).toContain('正在更新')
  expect(page.wrapper.get('.welding-results .app-report-table').attributes('aria-busy')).toBe('false')
  expect(page.wrapper.get('button[aria-label="第 2 页"]').attributes('disabled')).toBeUndefined()
  pending[0].resolve(data(pending[0].query, '第一次刷新'))
  await flushPromises()
  await page.submit()
  expect(getWeldingWorkpieces).toHaveBeenCalledTimes(3)
  expect(getWeldingWorkpieces.mock.lastCall?.[3]).toMatchObject({ lineId: 'weld-a', refresh: true })
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingWorkpieces.mock.lastCall?.[1].page).toBe(2)
  expect(getWeldingWorkpieces.mock.lastCall?.[3]).toMatchObject({ lineId: 'weld-a', refresh: false })
})

test('daily keeps verified rows through failure and distinguishes the next empty result', async () => {
  const page = await open()
  expect(page.wrapper.text()).toContain('25 件工件')
  getWeldingWorkpieces.mockRejectedValueOnce(new Error('来源不可用'))
  await page.submit()
  expect(page.wrapper.text()).toContain('来源不可用')
  expect(page.wrapper.text()).toContain('25 件工件')
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) =>
    data(query, '空区间', { items: [], total: 0, summary: { job_count: 0, involved_part_count: 0 } }))
  await page.click('重试')
  expect(page.wrapper.text()).not.toContain('来源不可用')
  const empty = page.wrapper.get('.welding-results .report-panel-state--empty')
  expect(empty.text()).toContain('当前条件下暂无焊接工件')
  expect(empty.text()).toContain('可在上方调整日期、设备或项目。')
  expect(empty.find('button').exists()).toBe(false)
})


test('the single report update refreshes all three scopes on the current page', async () => {
  const initial = deferred<ReturnType<typeof data>>()
  const refresh = deferred<ReturnType<typeof data>>()
  let currentQuery: WeldingQuery | undefined
  const meta = { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2],
    report_data: { stale: true, data_as_of: '2026-09-02' } }
  getWeldingMonths.mockResolvedValueOnce({ rows: [], totals: { weld_length_m: 0, working_hours: 0, involved_part_count: 0, job_count: 0 }, meta: {
    report_data: { stale: true, refresh_failed: true, data_as_of: '2026-09-02' },
  } })
  getWeldingWorkpieces.mockImplementationOnce((_kind, query) => {
    currentQuery = query
    return initial.promise
  })
  const page = await open({ ...dates, page: '2' })
  expect(getWeeklyReport).toHaveBeenCalledOnce()
  expect(getWeldingMonths).toHaveBeenCalledOnce()
  expect(page.wrapper.text()).not.toContain('首屏明细')
  if (!currentQuery) throw new Error('Report was not requested')
  initial.resolve(data(currentQuery, '首屏明细', { meta }))
  await flushPromises()
  expect(page.button('刷新')).toBeUndefined()
  expect(page.button('重试刷新')).toBeUndefined()
  getWeldingWorkpieces.mockImplementationOnce((_kind, query) => {
    currentQuery = query
    return refresh.promise
  })
  await page.click('更新报表')
  expect(page.wrapper.text()).toContain('首屏明细')
  expect(getWeldingWorkpieces.mock.lastCall?.[1].page).toBe(2)
  expect(getWeldingWorkpieces.mock.lastCall?.[3].refresh).toBe(true)
  expect(getWeeklyReport.mock.lastCall?.[3].refresh).toBe(true)
  expect(getWeldingMonths.mock.lastCall?.[4]).toBe(true)
  refresh.resolve(data(currentQuery, '更新后明细'))
  await flushPromises()
  expect(page.wrapper.text()).toContain('更新后明细')
  expect(page.wrapper.get('button[aria-current="page"]').attributes('aria-label')).toBe('第 2 页')
})
