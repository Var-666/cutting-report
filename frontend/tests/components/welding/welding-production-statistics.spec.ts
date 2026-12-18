// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import ReportChart from '@/components/reports/ReportChart.vue'
import { deferred } from '../../fixtures/type-fixtures'
import { data, dates, getLatestWeldingAnalysis, getWeeklyReport, getWeldingDailyWait, getWeldingMonths, getWeldingWorkpieces, job, open } from './welding-workflow-fixtures'

type ChartSeries = { data: unknown[]; name: string; type: string; xAxisIndex: number; yAxisIndex: number; lineStyle: { color: string } }
type ChartAxis = { name: string; data: string[]; axisLabel: { showMaxLabel: boolean } }
type ChartOption = { xAxis: ChartAxis; yAxis: ChartAxis; series: ChartSeries[]; color: string[]; tooltip: { formatter: (points: { dataIndex: number }[]) => string } }
type MonthlyChartOption = { grid: unknown[]; xAxis: ChartAxis[]; series: ChartSeries[] }

function chartOption(chart: Pick<VueWrapper<InstanceType<typeof ReportChart>>, 'props'>) {
  return chart.props('option') as ChartOption
}

test('daily waiting KPI shows each device and cutoff independently of report filters', async () => {
  const rows = [
    { device_no: 0, data_as_of: '2026-09-02T17:00:00+08:00', power_on_hours: 9, welding_hours: 2.5, waiting_hours: 6.5 },
    { device_no: 1, data_as_of: '2026-09-02T16:59:00+08:00', power_on_hours: 8, welding_hours: 5, waiting_hours: 3 },
  ]
  getWeldingDailyWait.mockResolvedValueOnce({ rows: [...rows].reverse() })
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => {
    const payload = data(query)
    payload.meta.devices = [0, 1]
    return payload
  })
  const page = await open({ ...dates, project_no: 'P01' })
  const card = page.wrapper.get('.welding-report-kpis [aria-label="每日等待时长"]')
  expect(getWeldingDailyWait).toHaveBeenCalledWith('weld-a', dates.end, expect.any(AbortSignal), false)
  const readings = () => card.findAll('[role="group"]').map(group => [
    group.attributes('aria-label'), group.get('.metric-value').text(), group.find('.metric-note').exists() ? group.get('.metric-note').text() : '',
  ])
  const both = [['设备 0', '6.50 h', '截至 17:00:00'], ['设备 1', '3.00 h', '截至 16:59:00']]
  expect(readings()).toEqual(both)
  expect(card.text()).toContain('2026年09月02日 · 全部项目')
  expect(card.text()).not.toContain('9.50')

  await page.select('设备', 0)
  await page.submit()
  expect(readings()).toEqual(both)
  expect(getWeldingDailyWait).toHaveBeenCalledOnce()

  const wait = deferred<unknown>()
  getWeldingDailyWait.mockImplementationOnce(() => wait.promise)
  await page.submit()
  expect(card.attributes('aria-busy')).toBe('true')
  expect(readings()).toEqual(both)
  expect(getWeldingDailyWait.mock.lastCall?.[3]).toBe(true)
  wait.resolve({ rows: [rows[0]] })
  await flushPromises()
  expect(readings()).toEqual([both[0], ['设备 1', '待核实', '']])

  getWeldingDailyWait.mockResolvedValueOnce({ rows: [{ ...rows[0], waiting_hours: 0 }, { ...rows[1], waiting_hours: null }] })
  await page.submit()
  const partial = [['设备 0', '0.00 h', '截至 17:00:00'], ['设备 1', '待核实', '截至 16:59:00']]
  expect(readings()).toEqual(partial)
  getWeldingDailyWait.mockRejectedValueOnce(new Error('只读权限不足'))
  await page.submit()
  expect(readings()).toEqual(partial)
  expect(card.get('[role="status"]').text()).toContain('刷新失败')
  expect(page.wrapper.text()).toContain('当前明细')
})

test('daily wait shows one loading or failure message before the first snapshot', async () => {
  const wait = deferred<unknown>()
  getWeldingDailyWait.mockImplementationOnce(() => wait.promise)
  const page = await open()
  const card = page.wrapper.get('[aria-label="每日等待时长"]')
  expect(card.attributes('aria-busy')).toBe('true')
  expect(card.text()).toContain('读取中')
  wait.reject(new Error('只读权限不足'))
  await flushPromises()
  expect(card.attributes('aria-busy')).toBe('false')
  expect(card.get('.metric-value').text()).toBe('读取失败')
  expect(card.get('.metric-value').attributes('title')).toBe('只读权限不足')
  expect(page.wrapper.text()).toContain('当前明细')
})

test('daily wait polls a pending refresh without resubmitting and retains each reading on failure', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const rows = [0, 1, 2].map(device_no => ({ device_no, waiting_hours: 1, data_as_of: '2026-09-02T12:00:00+08:00' }))
  const updated = rows.map(row => ({ ...row, waiting_hours: 2, data_as_of: '2026-09-02T13:00:00+08:00' }))
  getWeldingDailyWait.mockResolvedValueOnce({ rows })
    .mockResolvedValueOnce({ rows, meta: { report_data: { refreshing: true } } })
    .mockResolvedValueOnce({ rows: updated })
    .mockResolvedValueOnce({ rows: updated, meta: { report_data: { refresh_failed: true, stale: true } } })
  const page = await open()
  const card = page.wrapper.get('[aria-label="每日等待时长"]')
  await page.submit()
  expect(card.attributes('aria-busy')).toBe('true')
  const values = () => card.findAll('.metric-value').map(value => value.text())
  expect(values()).toEqual(['1.00 h', '1.00 h', '1.00 h'])
  await vi.advanceTimersByTimeAsync(5000)
  expect(card.attributes('aria-busy')).toBe('false')
  expect(values()).toEqual(['2.00 h', '2.00 h', '2.00 h'])
  expect(card.text()).toContain('13:00:00')
  await page.submit()
  expect(card.get('[role="status"]').text()).toContain('刷新失败')
  expect(values()).toEqual(['2.00 h', '2.00 h', '2.00 h'])
  expect(card.text()).toContain('13:00:00')
  await vi.advanceTimersByTimeAsync(5000)
  expect(getWeldingDailyWait.mock.calls.map(call => call[3])).toEqual([false, true, false, true])
})

test('the production page displays all aggregate rows when some workpiece details exceed the snapshot budget', async () => {
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => data(query, '当前明细', {
    total: 2, summary: { job_count: 3, involved_part_count: 2 },
    workpiece_jobs_limited: true,
    items: [
      job(query, '当前明细', { job_count: 2 }),
      job(query, '当前明细', { id: 2, serial_number: 'SERIAL-2', end_time: `${query.start} 08:20:00`, weld_length_m: 4.567, working_hours: 0.067 }),
    ],
  }))
  const { wrapper, router } = await open({ ...dates, device_no: '0' })
  const table = wrapper.get('table')
  expect(table.findAll('thead th').map(cell => cell.text())).toEqual([
    '项目号', '项目名称', '工件流水号', '最后作业结束时间', '焊接长度(m)', '焊接时间(h)', '作业数',
  ])
  const rows = table.findAll('tbody tr')
  expect(rows).toHaveLength(2)
  expect(rows[0].findAll('td').map(cell => cell.text())).toEqual([
    'P01', '当前明细', 'SERIAL-1', '2026年09月01日 08:30:00', '18.00', '0.20', '2',
  ])
  expect(rows[1].findAll('td').slice(4).map(cell => cell.text())).toEqual(['4.57', '0.07', '1'])
  expect(wrapper.text()).toContain('2 件工件 · 3 条作业')
  expect(wrapper.text()).toContain('部分工件的作业未纳入明细快照')
  expect(getWeldingWorkpieces.mock.lastCall?.[0]).toBe('workpieces')
  await router.push('/admin/welding/reports/parts?start=2026-09-03&end=2026-09-04&project_no=P2&page=3')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/admin/welding/reports')
  expect(getWeldingWorkpieces.mock.lastCall?.[1]).toMatchObject({ project_no: 'P2', page: 1 })
})

test('production cards and charts use interval statistics and stay tied to applied filters', async () => {
  const projectOutput = [
    { project_no: 'P01', project_name: '江屿号', project_status: 'linked', weld_length_m: 40, welding_time: 1, involved_part_count: 2 },
    { project_no: null, project_name: null, project_status: 'unassigned', weld_length_m: 8, welding_time: 0.25, involved_part_count: 0 },
  ]
  getWeeklyReport.mockImplementationOnce(async (_kind, query) => data(query, '近一周', {
    daily: [{ production_date: '2026-10-26', weld_length_m: 18, involved_part_count: 2 }],
    summary: { weld_length_m: 18, involved_part_count: 2 },
  }))
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, '当前明细', query.project_no === 'P02' ? {
    daily: [], items: [], total: 0, summary: { involved_part_count: 0, weld_length_m: 0, working_hours: 0 }, device_distribution: [],
  } : {
    daily: [
      { production_date: dates.start, weld_length_m: 18, involved_part_count: 2, job_count: 7 },
      { production_date: dates.end, weld_length_m: 30, involved_part_count: 0, job_count: 3 },
    ],
    project_output: projectOutput,
    summary: { involved_part_count: 2, weld_length_m: 48, working_hours: 1.25, flat_length_m: 20, vertical_length_m: 24, unknown_length_m: 4 },
  }))
  const page = await open()
  const cards = () => page.wrapper.findAll('.welding-report-kpis .home-kpi').map(card => [
    card.get('.home-kpi__title').text(), card.get('.n-statistic-value, .metric-value').text().replaceAll(' ', ''),
  ])
  const appliedCards = [['焊接件数', '2件'], ['焊接长度', '48.0m'], ['焊接时间', '1.3h'], ['每日等待时长', '待核实']]
  expect(cards()).toEqual(appliedCards)
  expect(page.button('查看趋势图')).toBeUndefined()
  expect(page.button('收起趋势图')).toBeUndefined()
  const [trend, process] = page.wrapper.findAllComponents(ReportChart)
  expect(page.wrapper.findAll('h2').map(title => title.text())).toEqual([
    '每日焊接趋势', '项目焊接产出', '焊接工艺长度占比', '焊接工件明细', '近 12 个月生产统计', '智能分析',
  ])
  expect(chartOption(trend).series.map(series => [series.name, series.data])).toEqual([
    ['焊接长度', [0, 0, 0, 0, 0, 0, 18]],
  ])
  expect(chartOption(trend).xAxis.data.at(-1)).toBe('2026-10-26')
  expect(chartOption(trend).yAxis.name).toBe('m')
  const choices = page.wrapper.get('[aria-label="每日趋势指标"]').findAll('input[type="radio"]')
  await choices[1].setValue(true)
  expect(chartOption(trend).yAxis.name).toBe('件')
  expect(chartOption(trend).series.map(series => [series.type, series.name, series.data])).toEqual([['bar', '焊接件数', [0, 0, 0, 0, 0, 0, 2]]])
  expect(chartOption(trend).tooltip.formatter([{ dataIndex: 6 }])).toContain('焊接长度  18 m\n焊接件数  2 件')
  const projectRows = () => page.wrapper.findAll('.project-bars li').map(row => [
    row.get('.project-label').text(), row.get('strong').text(), row.get('.project-values > small').text(),
  ])
  expect(projectRows()).toEqual([['江屿号 · P01', '40.000 m', '1.000 h · 2 件'], ['未归属项目', '8.000 m', '0.250 h · 0 件']])
  expect(chartOption(process).series[0].data).toEqual([
    { name: '平焊', value: 20 }, { name: '立焊', value: 24 }, { name: '未知工艺', value: 4 },
  ])
  expect(new Set(chartOption(process).color).size).toBe(3)
  const processTotal = page.wrapper.get('.process-total strong')
  expect(processTotal.text()).toBe('48')
  expect(processTotal.attributes('title')).toBe('48 m')
  expect(page.wrapper.findAll('.process-list li').map(row => row.findAll('span').slice(-1)[0].text())).toEqual(['41.7%', '50%', '8.3%'])
  expect(getWeldingWorkpieces).toHaveBeenCalledOnce()
  const plotted = () => page.wrapper.findAllComponents(ReportChart).map(chart => chartOption(chart).series.map(series => series.data))
  const plottedBeforePaging = plotted()
  const projectsBeforePaging = projectRows()
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingWorkpieces.mock.lastCall?.[1].page).toBe(2)
  expect(plotted()).toEqual(plottedBeforePaging)
  expect(projectRows()).toEqual(projectsBeforePaging)
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  expect(chartOption(trend).series[0].data.at(-1)).toBe(2)
  expect(cards()).toEqual(appliedCards)
  await page.submit()
  expect(cards().map(([, value]) => value)).toEqual(['0件', '0.0m', '0.0h', '待核实'])
  expect(page.wrapper.text()).toContain('当前条件下暂无焊接工件')
  expect(page.wrapper.findAllComponents(ReportChart)).toHaveLength(1)
  expect(chartOption(page.wrapper.getComponent(ReportChart)).series[0].data).toEqual(Array(7).fill(0))
  expect(page.wrapper.get('.welding-results table').element.closest('[aria-hidden="true"]')).not.toBeNull()
})

test('valid piece counts remain visible when no length distributions can be plotted', async () => {
  getWeeklyReport.mockImplementationOnce(async (_kind, query) => data(query, '近一周', {
    daily: [{ production_date: '2026-10-26', weld_length_m: 0, involved_part_count: 1 }],
    summary: { involved_part_count: 1, weld_length_m: 0 },
  }))
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => data(query, '当前明细', {
    daily: [{ production_date: dates.start, weld_length_m: 0, involved_part_count: 1 }],
    device_distribution: [{ device_no: 0, weld_length_m: 0 }],
    summary: { involved_part_count: 1, weld_length_m: 0 },
  }))
  const page = await open()
  expect(page.wrapper.findAllComponents(ReportChart)).toHaveLength(1)
  await page.wrapper.get('[aria-label="每日趋势指标"]').findAll('input[type="radio"]')[1].setValue(true)
  expect(chartOption(page.wrapper.getComponent(ReportChart)).series[0].data).toEqual([0, 0, 0, 0, 0, 0, 1])
  expect(page.wrapper.text()).toContain('暂无项目产出数据')
  expect(page.wrapper.text()).toContain('暂无有效工艺焊接长度')
})

test('the daily chart stays on the latest seven days with yesterday restored in the report', async () => {
  getWeeklyReport.mockImplementation(async (_kind, query) => data(query, '近一周', {
        daily: [
          { production_date: '2026-10-21', weld_length_m: 14, involved_part_count: 2 },
          { production_date: '2026-10-26', weld_length_m: 4, involved_part_count: 1 },
        ],
        summary: { weld_length_m: 18, involved_part_count: 2 },
      }))
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, '指定日期明细', {
        daily: [{ production_date: query.start, weld_length_m: 4, involved_part_count: 1 }],
        summary: { job_count: 1, weld_length_m: 4, working_hours: 0.25, involved_part_count: 1 },
      }))
  const yesterday = '2026-10-25'
  const page = await open({ start: yesterday, end: yesterday, project_no: 'P01', device_no: '0' })
  expect(getWeldingWorkpieces.mock.calls[0].slice(0, 2)).toEqual([
    'workpieces', expect.objectContaining({ start: yesterday, end: yesterday }),
  ])
  expect(getWeeklyReport.mock.calls[0][1]).toMatchObject({ start: '2026-10-20', end: '2026-10-26', project_no: 'P01', device_no: '0' })
  const panel = page.wrapper.get('.production-trend')
  expect(panel.text()).toContain('最近 7 天 · 2026-10-20 至 2026-10-26')
  expect(page.wrapper.get('.welding-report-kpis').text()).toContain('4.0')
  const option = chartOption(panel.getComponent(ReportChart))
  expect(option.xAxis.data).toEqual(['2026-10-20', '2026-10-21', '2026-10-22', '2026-10-23', '2026-10-24', '2026-10-25', '2026-10-26'])
  expect(option.xAxis.axisLabel.showMaxLabel).toBe(true)
  expect(option.series[0].data).toEqual([0, 14, 0, 0, 0, 0, 4])
  expect(panel.text()).toContain('近七天焊接件数 2')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeeklyReport).toHaveBeenCalledOnce()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.submit()
  expect(getWeeklyReport.mock.lastCall?.[1].project_no).toBe('P02')
  await page.router.push({ query: { ...dates, project_no: 'P02', device_no: '0' } })
  await flushPromises()
  expect(chartOption(panel.getComponent(ReportChart)).xAxis.data).toEqual(option.xAxis.data)
  expect(getWeeklyReport).toHaveBeenCalledTimes(2)
})

test('monthly chart and table share the same totals below the details and stay intact when details are paged', async () => {
  const monthly = [
    { production_month: '2026-10', period_start: '2026-10-01', period_end: '2026-10-02',
      weld_length_m: 15, involved_part_count: 3, working_hours: 1.5, job_count: 10, welding_time: 1.5, waiting_time: null },
    { production_month: '2026-09', period_start: '2026-09-30', period_end: '2026-09-30',
      weld_length_m: 5, involved_part_count: 1, working_hours: 0.5, job_count: 2, welding_time: 0.5, waiting_time: null },
  ]
  getWeldingMonths.mockResolvedValue({ rows: monthly, totals: { weld_length_m: 20, working_hours: 2, involved_part_count: 4, job_count: 12 } })
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, `作业第 ${query.page} 页`))
  const page = await open({ start: '2026-09-30', end: '2026-10-02' })
  const panel = page.wrapper.get('.report-trend-panel--summary-rows')
  expect(page.wrapper.findAll('h2').map(title => title.text()).slice(-3)).toEqual(['焊接工件明细', '近 12 个月生产统计', '智能分析'])
  const monthlyTrend = panel.getComponent(ReportChart)
  const option = monthlyTrend.props('option') as MonthlyChartOption
  expect(option.grid).toHaveLength(2)
  expect(option.xAxis.map(axis => axis.data)).toEqual([['2026-09', '2026-10'], ['2026-09', '2026-10']])
  expect(option.series.map(series => [series.name, series.type, series.xAxisIndex, series.yAxisIndex, series.data])).toEqual([
    ['焊接长度', 'line', 0, 0, [5, 15]], ['焊接件数', 'line', 1, 1, [1, 3]],
  ])
  expect(new Set(option.series.map(series => series.lineStyle.color)).size).toBe(2)
  expect(panel.findAll('input[type="radio"]')).toHaveLength(0)
  expect(panel.findAll('thead th').map(cell => cell.text())).toEqual([
    '序号', '生产月份', '焊接长度(m)', '焊接时间(h)', '焊接件数', '作业数',
  ])
  const monthlyRows = () => panel.findAll('tbody tr').filter(row => !row.find('.n-data-table-td--summary').exists())
    .map(row => row.findAll('td').map(cell => cell.text()))
  expect(monthlyRows()).toEqual([
    ['1', '2026年10月', '15.000', '1.500', '3', '10'],
    ['2', '2026年09月', '5.000', '0.500', '1', '2'],
  ])
  expect(panel.findAll('.n-data-table-td--summary').map(cell => cell.text())).toEqual(['汇总', '', '20.000', '2.000', '4', '12'])
  const applied = monthlyRows()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getWeldingWorkpieces.mock.lastCall?.[1]).toMatchObject({ page: 2 })
  expect(getWeldingWorkpieces.mock.lastCall?.[1].project_no).toBeUndefined()
  expect(getWeldingMonths).toHaveBeenCalledExactlyOnceWith('weld-a', '', '', expect.any(AbortSignal), false)
  expect(monthlyRows()).toEqual(applied)
  expect(monthlyTrend.props('option')).toBe(option)
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 2 页')
  await page.submit()
  expect(getWeldingMonths.mock.lastCall?.slice(0, 3)).toEqual(['weld-a', 'P02', ''])
})

test('monthly panel preserves independent loading, retry and empty states', async () => {
  const monthlyReply = deferred<unknown>()
  getWeldingMonths.mockImplementationOnce(() => monthlyReply.promise)
  const page = await open()
  const panel = page.wrapper.get('.report-trend-panel--summary-rows')
  expect(panel.get('[role="status"]').text()).toContain('正在读取月度焊接数据')
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('当前明细')
  monthlyReply.reject(new Error('月度数据暂时不可用'))
  await flushPromises()
  expect(panel.get('[role="alert"]').text()).toContain('月度焊接数据读取失败')
  await page.click('重新查询')
  expect(panel.text()).toContain('暂无月度焊接数据')
  expect(panel.find('button').exists()).toBe(false)
  expect(getWeldingMonths.mock.lastCall?.[4]).toBe(true)
})

test('quick returns reuse fresh welding data, then recheck live values and expired snapshots', async () => {
  const { router } = await open()
  const report = router.currentRoute.value.fullPath
  const revisit = async (elapsed: number) => {
    await router.push('/admin/settings/database')
    await flushPromises()
    vi.setSystemTime(Date.now() + elapsed)
    await router.push(report)
    await flushPromises()
  }
  const snapshots = [getWeeklyReport, getWeldingMonths, getWeldingWorkpieces, getWeldingDailyWait]
  const live = [getLatestWeldingAnalysis]
  await revisit(500)
  expect([...snapshots, ...live].map(read => read.mock.calls.length)).toEqual([1, 1, 1, 1, 1])
  await revisit(10_000)
  for (const read of live) expect(read).toHaveBeenCalledTimes(2)
  for (const read of snapshots) expect(read).toHaveBeenCalledOnce()
  await revisit(300_000)
  for (const read of snapshots) expect(read).toHaveBeenCalledTimes(2)
})
