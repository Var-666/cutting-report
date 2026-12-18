// @vitest-environment jsdom

import { expect, test } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import StandardReportQuery from '@/components/reports/StandardReportQuery.vue'
import { deferred } from '../../fixtures/type-fixtures'
import { chartOptions, getEnergyRange, getLeadershipRange, openReport } from './production-report-fixtures'

const rangeA = { start: '2026-09-01', end: '2026-09-02' }
const rangeB = { start: '2026-09-03', end: '2026-09-04' }
const rangeC = { start: '2026-09-05', end: '2026-09-06' }

function reportRangeResult(kind: 'equipment' | 'leadership', start: string, end: string, measurement: number) {
  if (kind === 'equipment') {
    return { task_report: { period_start: start, period_end: end,
      equipment_scope: ['Cutter01'], units: { electricity: 'kWh', gas: 'Nm³' }, summary: { task_count: 1 },
      records: [{ task_id: 'manual-range', production_time: `${start}T08:00:00`, electricity_consumption: measurement }],
    } }
  }
  return { snapshot: { data_as_of: end }, comparison_metrics: {}, daily_records: [{ period_start: start, cut_length_m: measurement }] }
}

test.each([
  ['leadership', getLeadershipRange, '区间每日趋势图'],
  ['equipment', getEnergyRange, '任务能耗图'],
] as const)('%s back and forward restore dated results, ignore obsolete replies and preserve unsubmitted dates on chart changes', async (kind, read, chartLabel) => {
  const pending: { start: string; end: string; signal?: AbortSignal | null; finish: (value: number) => void }[] = []
  let hold = false
  read.mockImplementation(async ({ start, end, signal }) => hold
    ? new Promise(resolve => pending.push({ start, end, signal, finish: value => resolve(reportRangeResult(kind, start, end, value)) }))
    : reportRangeResult(kind, start, end, 19))
  const { wrapper, router } = await openReport(kind, { ...rangeA, chart: 'bar' })
  const chart = () => chartOptions(chartLabel).series[0].data
  const control = () => wrapper.getComponent(StandardReportQuery)
  expect(chart()).toContain(19)
  hold = true
  await router.push({ query: { ...rangeB, chart: 'line' } })
  await flushPromises()
  expect(pending).toHaveLength(1)
  expect(control().props('loading')).toBe(true)
  expect(chart()).toContain(19)
  expect(router.currentRoute.value.query).toMatchObject({ ...rangeB, chart: 'line' })
  router.back()
  await flushPromises()
  expect(pending[0].signal?.aborted).toBe(true)
  pending[0].finish(59)
  await flushPromises()
  expect(chart()).not.toContain(59)
  expect(control().props('loading')).toBe(false)
  expect(control().props('chartType')).toBe('bar')

  router.forward()
  await flushPromises()
  expect(pending).toHaveLength(2)
  pending[1].finish(29)
  await flushPromises()
  expect(chart()).toContain(29)
  expect(control().props('chartType')).toBe('line')
  control().vm.$emit('update:startDate', '2026-08-17')
  await flushPromises()
  control().vm.$emit('update:chartType', 'bar')
  await flushPromises()
  expect(control().props('startDate')).toBe('2026-08-17')
  expect(control().props('dateDirty')).toBe(true)
  expect(router.currentRoute.value.query).toEqual({ ...rangeB, chart: 'bar' })
  expect(pending).toHaveLength(2)
})

test.each([
  ['leadership', getLeadershipRange, '区间每日趋势图'],
  ['equipment', getEnergyRange, '任务能耗图'],
] as const)('%s a newer linked range wins when the old and new requests resolve in reverse order', async (kind, read, chartLabel) => {
  const pending: { start: string; end: string; signal?: AbortSignal | null; finish: (value: number) => void }[] = []
  let hold = false
  read.mockImplementation(async ({ start, end, signal }) =>
    hold ? new Promise(resolve => pending.push({ start, end, signal, finish: value => resolve(reportRangeResult(kind, start, end, value)) }))
      : reportRangeResult(kind, start, end, 19))
  const { router, wrapper } = await openReport(kind, rangeA)
  hold = true
  await router.push({ query: rangeB })
  await flushPromises()
  await router.push({ query: { ...rangeC, chart: 'line' } })
  await flushPromises()
  expect(pending.map(call => call.start)).toEqual([rangeB.start, rangeC.start])
  expect(pending[0].signal?.aborted).toBe(true)
  pending[1].finish(32)
  await flushPromises()
  pending[0].finish(11)
  await flushPromises()
  expect(chartOptions(chartLabel).series[0].data).toContain(32)
  expect(chartOptions(chartLabel).series[0].data).not.toContain(11)
  expect(router.currentRoute.value.query).toEqual({ ...rangeC, chart: 'line' })
  expect(wrapper.getComponent(StandardReportQuery).props('loading')).toBe(false)
})

test.each([
  ['leadership', getLeadershipRange],
  ['equipment', getEnergyRange],
] as const)('%s choosing a chart while a submitted request is pending applies its dates only after success', async (kind, read) => {
  read.mockImplementation(async ({ start, end }) => reportRangeResult(kind, start, end, 19))
  const { wrapper, router } = await openReport(kind, rangeA)
  const before = read.mock.calls.length
  const response = deferred<ReturnType<typeof reportRangeResult>>()
  read.mockImplementationOnce(() => response.promise)
  const control = wrapper.getComponent(StandardReportQuery)
  control.vm.$emit('update:startDate', rangeB.start)
  control.vm.$emit('update:endDate', rangeB.end)
  await flushPromises()
  control.vm.$emit('submit')
  await flushPromises()
  control.vm.$emit('update:chartType', 'line')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ ...rangeA, chart: 'line' })
  expect(read.mock.calls.slice(before)).toEqual([[expect.objectContaining({ start: rangeB.start, end: rangeB.end, signal: expect.any(AbortSignal) })]])
  expect(read.mock.lastCall?.[0].signal?.aborted).toBe(false)
  response.resolve(reportRangeResult(kind, rangeB.start, rangeB.end, 36))
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ ...rangeB, chart: 'line' })
  expect(control.props('loading')).toBe(false)
})
