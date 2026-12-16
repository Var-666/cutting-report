// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import type { EnergyPeriodReport } from '../src/api/generated/types.gen'
import { reportCache } from '../src/api/reportCache'
import { REPORT_POLL_INTERVAL } from '../src/api/reportRequests'
import { useEnergyReportSummary } from '../src/composables/useEnergyReportSummary'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ref } from 'vue'
import { cuttingLine, deferred } from './type-fixtures'

const requests: { url: URL; signal: AbortSignal }[] = []
const readSummary = vi.fn<() => Response | Promise<Response>>()
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  readSummary.mockReset()
  requests.length = 0
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel') && options?.method === 'POST') return Response.json({ success: true })
    assert.equal(url.pathname, '/api/v1/energy-report/monthly-range')
    assert.equal(url.searchParams.get('refresh'), null)
    assert.ok(options?.signal)
    requests.push({ url, signal: options.signal })
    return readSummary()
  })
})
afterEach(() => {
  vi.useRealTimers()
  resetDeviceContext()
  reportCache.clear()
})

const date = '2026-10-27'
const channel = { value: null, status: 'missing', label: '缺失' }
const totals = { electricity: channel, gas: channel }
const snapshot = (version: string): EnergyPeriodReport => ({
  units: { electricity: 'kWh', gas: 'Nm³' }, notice: '', source_name: 'meter', timezone: 'Asia/Shanghai',
  configuration_error: null, energy_connected: true, equipment_scope: ['Cutter01'], parameters: {},
  period_start: '2025-11-01', period_end: date, summary: totals,
  rows: [{ report_date: '2026-10', ...totals, task_count: 0, work_time_seconds: 0 }],
  total_task_count: 0, total_work_time_seconds: 0, saved_day_count: 360, elapsed_day_count: 362,
  calendar_day_count: 362, syncing: true, missing_day_count: 2, analysis_source_version: version,
})
const response = (data: EnergyPeriodReport) => Response.json({ success: true, data })
const tick = () => vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL)

test('monthly summary catches up once per interval and stops after completion and reactivation', async () => {
  const active = ref(true)
  const summary = useEnergyReportSummary(active, date)
  const initial = snapshot('first')
  const completed = { ...snapshot('complete'), syncing: false, missing_day_count: 0 }
  const pending = deferred<Response>()
  readSummary.mockReturnValueOnce(pending.promise)
  await summary.applyMonthlySummary(initial)
  active.value = false
  summary.pauseSummary()
  await tick()
  expect(requests).toHaveLength(0)
  active.value = true
  summary.scheduleSummaryRefresh(initial)
  summary.scheduleSummaryRefresh(initial)
  await tick()
  summary.scheduleSummaryRefresh(initial)
  await tick()
  expect(requests).toHaveLength(1)
  expect(requests[0].url.searchParams.get('start_date')).toBe('2025-11-01')
  expect(requests[0].url.searchParams.get('end_date')).toBe(date)
  pending.resolve(response(completed))
  await vi.advanceTimersByTimeAsync(0)
  expect(summary.monthlyReport.value).toEqual(completed)
  summary.pauseSummary()
  summary.scheduleSummaryRefresh(completed)
  await tick()
  expect(requests).toHaveLength(1)
})

test('failed monthly checks retain data and require a deliberate refresh to resume', async () => {
  const active = ref(true)
  const summary = useEnergyReportSummary(active, date)
  const initial = snapshot('retained')
  readSummary.mockReturnValueOnce(Response.json({ detail: 'meter unavailable' }, { status: 500 }))
  await summary.applyMonthlySummary(initial)
  await tick()
  expect(summary.monthlyReport.value).toEqual(initial)
  expect(summary.summaryRefreshError.value).toBe('meter unavailable')
  active.value = false
  summary.pauseSummary()
  active.value = true
  summary.scheduleSummaryRefresh(initial)
  await tick()
  expect(requests).toHaveLength(1)
  await summary.applyMonthlySummary(initial, true)
  expect(summary.summaryRefreshError.value).toBe('')
  readSummary.mockImplementation(() => response({ ...initial, syncing: false }))
  await tick()
  expect(requests).toHaveLength(2)
})

test('75 monthly checks exhaust the budget across hiding and reopening the report', async () => {
  const active = ref(true)
  const summary = useEnergyReportSummary(active, date)
  const initial = snapshot('retained')
  readSummary.mockImplementation(() => response(initial))
  await summary.applyMonthlySummary(initial)
  await vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL * 76)
  expect(requests).toHaveLength(75)
  active.value = false
  summary.pauseSummary()
  active.value = true
  summary.scheduleSummaryRefresh(initial)
  await tick()
  expect(requests).toHaveLength(75)
})

test('changing the summary scope and pausing both abort running checks and reject late data', async () => {
  const active = ref(true)
  const summary = useEnergyReportSummary(active, date)
  const oldRequest = deferred<Response>()
  const currentRequest = deferred<Response>()
  readSummary.mockReturnValueOnce(oldRequest.promise).mockReturnValueOnce(currentRequest.promise)
  await summary.applyMonthlySummary(snapshot('old-scope'))
  await tick()
  summary.resetSummaryScope('2026-09-15')
  expect(requests[0].signal.aborted).toBe(true)
  expect(summary.monthlyReport.value).toBeNull()
  await summary.applyMonthlySummary(snapshot('current-scope'), true)
  oldRequest.resolve(response({ ...snapshot('obsolete'), syncing: false }))
  await tick()
  expect(summary.monthlyReport.value?.analysis_source_version).toBe('current-scope')
  expect(requests[1].url.searchParams.get('start_date')).toBe('2025-10-01')
  expect(requests[1].url.searchParams.get('end_date')).toBe('2026-09-15')
  active.value = false
  summary.pauseSummary()
  expect(requests[1].signal.aborted).toBe(true)
  currentRequest.resolve(response(snapshot('after-leave')))
  await tick()
  expect(summary.monthlyReport.value?.analysis_source_version).toBe('current-scope')
  expect(requests).toHaveLength(2)
})
