// @vitest-environment jsdom

import { expect, test } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { appliedOption, chartInit, getEnergyMonthlyRange, getEnergyRange, getLeadershipRange, getLeadershipReport,
  getTaskEnergyDay, openReport, taskEnergyDay } from './production-report-fixtures'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import { uiFontFamily } from '@/theme/reportVariables'
import EnergyPeriodReportView from '@/views/EnergyPeriodReportView.vue'
import LeadershipReportView from '@/views/LeadershipReportView.vue'

test('task energy shows numeric zero and missing readings with their evidence and retains rows on summary failure', async () => {
  getEnergyMonthlyRange.mockRejectedValue(new Error('月度统计不可用'))
  const { wrapper } = await openReport()
  const table = wrapper.get('[aria-label="任务能耗明细表"]')
  expect(table.findAll('thead th').map(cell => cell.text())).toEqual(['序号', '工程号', '船名', '分段名', '任务开始', '切割时长', '电耗', '气耗'])
  const rows = table.findAll('tbody tr').slice(0, 5)
  expect(rows[0].findAll('td').slice(1, 4).map(cell => cell.text())).toEqual(['--', '--', '--'])
  expect(rows[1].findAll('td').slice(1, 4).map(cell => cell.text())).toEqual(['CMYZ0170', '非船', '804C'])
  expect(rows.map(row => row.findAll('td').slice(-2).map(cell => cell.text())))
    .toEqual([['27.4', '0.0'], ['27.4', '1.0'], ['27.4', '1.0'], ['27.4', '--'], ['27.4', '--']])
  const reading = rows[2].findAll('td').slice(-1)[0].get('button[aria-label="气耗（Nm³） 1.0，查看读数依据"]')
  expect(reading.attributes('aria-description')).toContain('08:00～08:30')
  await reading.trigger('click')
  expect(reading.attributes('aria-expanded')).toBe('true')
  expect(document.getElementById(reading.attributes('aria-controls') ?? '')?.textContent).toContain('08:00～08:30')
  await reading.trigger('keydown', { key: 'Escape' })
  expect(reading.attributes('aria-expanded')).toBe('false')
  await reading.trigger('click')
  const nextReading = rows[3].get('button[aria-label^="电耗"]')
  await reading.trigger('blur', { relatedTarget: nextReading.element })
  expect(reading.attributes('aria-expanded')).toBe('false')
  expect(wrapper.findAll('[role="alert"]').some(alert => alert.text().includes('月度统计不可用'))).toBe(true)
})

test.each([
  ['equipment', ['任务能耗图', '月度能耗图'], '27.4'],
  ['leadership', ['区间每日趋势图', '近12个月月度趋势图'], '25.1'],
] as const)('%s reconnects chart observers on return and disposes after leaving the cache', async (kind, labels, measurement) => {
  const { wrapper, router, observers } = await openReport(kind)
  const chartObserver = () => observers.filter(observer => observer.observed.some(node => node.getAttribute('role') === 'img')).at(-1)
  const first = chartObserver()
  if (!first) throw new Error('Chart resize observer was not installed')
  expect(first.observed.map(node => node.getAttribute('aria-label'))).toEqual(labels)
  const charts = chartInit.mock.results.map(result => result.value)
  expect(charts).toHaveLength(2)
  charts.forEach(chart => {
    expect(appliedOption(chart).textStyle.fontFamily).toBe(uiFontFamily)
    chart.resize.mockClear()
  })
  first.notify()
  for (const chart of charts) expect(chart.resize).toHaveBeenCalledOnce()
  await router.push('/other')
  await flushPromises()
  expect(first.disconnect).toHaveBeenCalledOnce()
  first.notify()
  for (const chart of charts) {
    expect(chart.resize).toHaveBeenCalledOnce()
    expect(chart.dispose).not.toHaveBeenCalled()
  }
  await router.push(`/${kind}`)
  await flushPromises()
  const reopened = chartObserver()
  if (!reopened) throw new Error('Chart resize observer was not restored')
  expect(reopened).not.toBe(first)
  expect(reopened.observed).toHaveLength(2)
  expect(wrapper.findAll('tbody').some(table => table.text().includes(measurement))).toBe(true)
  expect(chartInit).toHaveBeenCalledTimes(2)
  wrapper.unmount()
  expect(reopened.disconnect).toHaveBeenCalledOnce()
  for (const chart of charts) expect(chart.dispose).toHaveBeenCalledOnce()
})

test.each([
  ['equipment', '月度能耗图', '任务能耗图'],
  ['leadership', '近12个月月度趋势图', '区间每日趋势图'],
] as const)('%s query and export keep the twelve-month summary independent of the selected detail range', async (kind, summaryLabel, detailLabel) => {
  const { wrapper, router } = await openReport(kind)
  const readRange = kind === 'equipment' ? getEnergyRange : getLeadershipRange
  const baseline = kind === 'equipment' ? getEnergyMonthlyRange : getLeadershipReport
  const count = baseline.mock.calls.length
  readRange.mockImplementation(async ({ start, end }) => {
    if (kind === 'equipment') {
      const day = taskEnergyDay()
      return { task_report: { ...day, period_start: start, period_end: end,
        analysis_source_version: 'applied-detail',
        records: [{ ...day.records[0], production_time: `${start}T09:00:00`, electricity_consumption: 42 }] } }
    }
    return { snapshot: { data_as_of: end }, analysis_source_version: 'applied-detail',
      comparison_metrics: {}, daily_records: [{ period_start: start, task_count: 3, cut_length_m: 42, groove_length_m: 0, work_time_seconds: 900 }] }
  })
  const area = (label: string) => wrapper.get(`[role="img"][aria-label="${label}"]`).element.closest('section')?.textContent
  expect(area(summaryLabel)).toContain('2025年12月01日 至 2026年11月07日')
  await router.push(`/${kind}?start=2026-09-01&end=2026-09-02`)
  await flushPromises()
  expect(readRange).toHaveBeenLastCalledWith(expect.objectContaining({ start: '2026-09-01', end: '2026-09-02', signal: expect.any(AbortSignal) }))
  expect(baseline.mock.calls).toHaveLength(count)
  const details = kind === 'equipment' ? area(detailLabel) : wrapper.get('[aria-label="每日生产明细"]').text()
  expect(details).toContain('42.0')
  expect(area(detailLabel)).toContain('2026年09月01日 至 2026年09月02日')
  expect(area(summaryLabel)).toContain('2025年12月01日 至 2026年11月07日')
  const view = wrapper.getComponent(kind === 'equipment' ? EnergyPeriodReportView : LeadershipReportView)
  const query = view.getComponent(StandardReportQuery)
  query.vm.$emit('update:startDate', '2026-08-05')
  query.vm.$emit('update:chartType', 'line')
  await flushPromises()
  expect(query.props('dateDirty')).toBe(true)
  expect(view.getComponent(AnalysisPanel).props()).toMatchObject({
    reportType: kind, periodStart: '2026-09-01', periodEnd: '2026-09-02', dataVersion: 'applied-detail',
    summaryPeriodStart: '2025-12-01', summaryPeriodEnd: '2026-11-07',
    summaryDataVersion: kind === 'equipment' ? 'energy-twelve-months' : 'leadership-twelve-months',
  })
  query.vm.$emit('export', 'html')
  expect(view.emitted('export')).toEqual([[expect.objectContaining({
    report_type: kind, period_start: '2026-09-01', period_end: '2026-09-02',
    parameters: expect.objectContaining({ chart_type: 'line', summary_period_start: '2025-12-01', summary_period_end: '2026-11-07' }),
  }), 'html']])
})

test.each([
  ['equipment', getTaskEnergyDay],
  ['leadership', getLeadershipReport],
] as const)('%s reloads the source when the analysis requests a refreshed version', async (kind, load) => {
  const { wrapper } = await openReport(kind)
  const reads = load
  const before = reads.mock.calls.length
  const panel = wrapper.getComponent(AnalysisPanel)
  expect(panel.props('versionCheckEnabled')).toBe(true)
  panel.vm.$emit('refresh-report')
  await flushPromises()
  expect(reads.mock.calls).toHaveLength(before + 1)
  expect(reads.mock.lastCall?.[0]).toMatchObject({ refresh: true, signal: expect.any(AbortSignal) })

  const monthly = (kind === 'equipment' ? getEnergyMonthlyRange : getLeadershipReport)
  const monthlyCount = monthly.mock.calls.length
  const form = wrapper.getComponent(StandardReportQuery).get('form')
  expect(form.get('button[type="submit"]').text()).toBe('更新报表')
  await form.trigger('submit')
  await flushPromises()
  expect(reads.mock.calls).toHaveLength(before + 2)
  const manualRefreshes = monthly.mock.calls.slice(monthlyCount).filter(([request]) => request.refresh)
  expect(manualRefreshes).toHaveLength(1)
})
