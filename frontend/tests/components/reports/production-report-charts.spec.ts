// @vitest-environment jsdom

import { expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import { deferred } from '../../fixtures/type-fixtures'
import { appliedOption, chartInit, chartOptions, getEnergyDay, getEnergyMonthlyRange, getEnergyRange,
  getLeadershipRange, getLeadershipReport, getTaskEnergyDay, openReport } from './production-report-fixtures'

test('leadership chart choices retain daily work hours and monthly completion totals on their own axes', async () => {
  const rows = [
    { period_start: '2026-10-23', task_count: 4, cut_length_m: 12.4, groove_length_m: 0, work_time_seconds: 3600 },
    { period_start: '2026-10-22', task_count: 8, cut_length_m: 42.5, groove_length_m: 2.6, work_time_seconds: 7200 },
  ]
  const original = structuredClone(rows)
  const monthly = rows.map((row, index) => ({ ...row, period_start: index ? '2026-09-01' : '2026-10-01' }))
  getLeadershipReport.mockResolvedValue({ snapshot: {}, comparison_metrics: {}, daily_records: rows, monthly_records: monthly })
  getLeadershipRange.mockResolvedValue({ snapshot: {}, comparison_metrics: {}, daily_records: rows })
  const { wrapper, router } = await openReport('leadership')
  await router.push('/leadership?start=2026-10-22&end=2026-10-23')
  await flushPromises()
  for (const mode of ['bar_line', 'bar', 'line', 'area'] as const) {
    wrapper.getComponent(StandardReportQuery).vm.$emit('update:chartType', mode)
    await flushPromises()
    const daily = chartOptions('区间每日趋势图')
    const summary = chartOptions('近12个月月度趋势图')
    expect(daily.legend.data).toEqual(['切割长度', '坡口长度', '切割工时'])
    expect(summary.legend.data).toEqual(['切割长度', '坡口长度', '完成任务'])
    expect(daily.series.map(series => series.data)).toEqual([[42.5, 12.4], [2.6, 0], [2, 1]])
    expect(summary.series.map(series => series.data)).toEqual([[42.5, 12.4], [2.6, 0], [8, 4]])
    expect(daily.yAxis.map(axis => axis.name)).toEqual(['长度（米）', '工时（小时）'])
    expect(daily).toMatchObject({ grid: { right: 58 } })
    expect(summary.yAxis.map(axis => axis.name)).toEqual(['长度（米）', '任务数'])
    const types = mode === 'bar_line' ? ['bar', 'bar', 'line'] : Array(3).fill(mode === 'bar' ? 'bar' : 'line')
    for (const option of [daily, summary]) {
      expect(option.series.map(series => series.type)).toEqual(types)
      expect(option.series.map(series => series.yAxisIndex ?? 0)).toEqual([0, 0, 1])
    }
  }
  expect(rows).toEqual(original)
})

test('leadership marks large output changes while keeping small changes and duration neutral', async () => {
  getLeadershipRange.mockResolvedValue({
    snapshot: { data_as_of: '2026-10-01' }, daily_records: [],
    current_month_total: { task_count: 120, cut_length_m: 80, groove_length_m: 119, work_time_seconds: 160 },
    comparison_metrics: { task_count: 20, cut_length_m: -20, groove_length_m: 19, work_time_seconds: 60 },
    comparison_total: { task_count: 100, cut_length_m: 100, groove_length_m: 100, work_time_seconds: 100 },
  })
  const { wrapper } = await openReport('leadership', { start: '2026-10-01', end: '2026-10-01' })
  const changes = wrapper.findAll('.metric-comparison > span')
  expect(changes.map(change => change.classes())).toEqual([['up'], ['down'], [], []])
  expect(changes[3].text()).toContain('60%')
})

test('leadership charts pad missing calendar dates without treating them as verified production zero', async () => {
  const rows = [
    { period_start: '2026-10-01', task_count: 3, cut_length_m: 30, groove_length_m: 0, work_time_seconds: 3600 },
    { period_start: '2026-10-03', task_count: 4, cut_length_m: 40, groove_length_m: 2, work_time_seconds: 7200 },
  ]
  getLeadershipRange.mockResolvedValue({ snapshot: {}, comparison_metrics: {}, daily_records: rows })
  const { wrapper, router } = await openReport('leadership')
  await router.push('/leadership?start=2026-10-01&end=2026-10-28')
  await flushPromises()
  const daily = () => chartOptions('区间每日趋势图')
  expect(daily().xAxis.data).toHaveLength(28)
  expect(daily().xAxis.data.slice(0, 4)).toEqual(['10-01', '10-02', '10-03', '10-04'])
  expect(daily().xAxis.data.at(-1)).toBe('10-28')
  expect(daily().series.map(series => series.data.slice(0, 4))).toEqual([[30, null, 40, null], [0, null, 2, null], [1, null, 2, null]])
  expect(wrapper.get('h1').text()).toBe('cutting-a生产报表')
  expect(wrapper.findAll('.report-kpi-grid .home-kpi__title').map(node => node.text())).toEqual(['完成任务', '切割长度', '坡口长度', '切割时长'])
  expect(wrapper.findAll('h2').map(node => node.text())).toEqual(['生产趋势', '每日生产明细', '近 12 个月生产统计'])
  const panel = wrapper.get('h2').element.closest('section')?.nextElementSibling
  const days = [...(panel?.querySelectorAll('tbody tr:not(:has(.n-data-table-td--summary)) > td:nth-child(2)') ?? [])].map(cell => cell.textContent?.trim())
  expect(days.sort()).toEqual(['2026年10月01日', '2026年10月03日'])
  await router.push('/leadership?start=2024-02-28&end=2024-03-01')
  await flushPromises()
  expect(daily().xAxis.data).toEqual(['02-28', '02-29', '03-01'])
  await router.push('/leadership?start=2025-12-31&end=2026-02-01')
  await flushPromises()
  expect(daily().xAxis.data).toHaveLength(33)
  expect(daily().series[0].data).toHaveLength(33)
})

test.each(['leadership', 'equipment', 'workshop'] as const)('%s charts recover the theme when a cached page is shown again', async kind => {
  const { router, theme } = await openReport(kind)
  const reads = [getLeadershipReport, getLeadershipRange, getEnergyDay, getTaskEnergyDay, getEnergyMonthlyRange]
  const before = reads.map(read => read.mock.calls.length)
  const beforeTheme = chartInit.mock.results.map(({ value }) => value)
  expect(beforeTheme).toHaveLength(2)
  if (kind === 'workshop') {
    for (const chart of beforeTheme) {
      expect(chart.setOption).toHaveBeenCalledOnce()
      expect(chart.resize).not.toHaveBeenCalled()
    }
  }
  theme.setThemeScheme('dark')
  await flushPromises()
  expect(beforeTheme.every(chart => chart.dispose.mock.calls.length === 1)).toBe(true)
  expect(chartInit.mock.calls.slice(-2).map(call => call[1])).toEqual(['dark', 'dark'])
  expect(reads.map(read => read.mock.calls.length)).toEqual(before)
  const original = theme.themeColor
  theme.updateThemeColors('primary', '#cc4400')
  await flushPromises()
  expect(chartInit.mock.results.slice(-2).some(({ value }) =>
    JSON.stringify(appliedOption(value)).includes(theme.themeColor))).toBe(true)
  expect(reads.map(read => read.mock.calls.length)).toEqual(before)
  await router.push('/other')
  await flushPromises()
  const count = chartInit.mock.calls.length
  theme.setThemeScheme('light')
  theme.updateThemeColors('primary', original)
  await flushPromises()
  expect(chartInit).toHaveBeenCalledTimes(count)
  await router.push(`/${kind}`)
  await flushPromises()
  expect(chartInit.mock.calls.slice(-2).map(call => call[1])).toEqual([undefined, undefined])
})

test('equipment resumes the cached monthly poll and updates its chart when the meter summary is ready', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const initial = { syncing: true, missing_day_count: 2, rows: [{ report_date: '2026-11-01', electricity: { value: 9 }, gas: { value: 2 } }] }
  const completed = { syncing: false, missing_day_count: 0, rows: [{ report_date: '2026-11-01', electricity: { value: 42 }, gas: { value: 8 } }] }
  getEnergyDay.mockImplementation(() => new Promise(() => {}))
  const pending = deferred<typeof completed>()
  const summary = getEnergyMonthlyRange.mockResolvedValueOnce(initial).mockImplementation(() => pending.promise)
  const { wrapper, router } = await openReport()
  const old = summary.mock.calls.length
  const polls = () => summary.mock.calls.slice(old).filter(([request]) => !request.refresh)
  const electricity = () => chartOptions('月度能耗图').series[0].data
  expect(electricity()).toEqual([9])
  await router.push('/other')
  await vi.advanceTimersByTimeAsync(5000)
  expect(polls()).toHaveLength(0)
  await router.push('/equipment')
  await flushPromises()
  await vi.advanceTimersByTimeAsync(5000)
  expect(polls()).toHaveLength(1)
  wrapper.getComponent(StandardReportQuery).vm.$emit('update:chartType', 'line')
  await vi.advanceTimersByTimeAsync(5000)
  expect(polls()).toHaveLength(1)
  const taskOptions = chartOptions('任务能耗图')
  pending.resolve(completed)
  await flushPromises()
  expect(electricity()).toEqual([42])
  expect(chartOptions('任务能耗图')).toBe(taskOptions)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(polls()).toHaveLength(1)
})
