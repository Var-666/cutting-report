// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { h, KeepAlive } from 'vue'
import type { VNode } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import type { LocationQueryRaw } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import { reportCache } from '../src/api/reportCache'
import { REPORT_POLL_INTERVAL } from '../src/api/reportRequests'
import { useEnergyReportQuery } from '../src/composables/useEnergyReportQuery'
import { cuttingLine, deferred } from './type-fixtures'

const today = '2026-10-27'
const range = { start: '2026-09-01', end: '2026-09-02' }
const task = (version: string, refreshing = false) => ({
  analysis_source_version: version, records: [], meta: { report_data: { refreshing } },
})
const summary = { rows: [] }
const json = (data: unknown) => Response.json({ success: true, data })
const outage = (detail: string) => Response.json({ detail }, { status: 500 })
const tick = () => vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL)
const readDaily = vi.fn<() => Response | Promise<Response>>()
const readDay = vi.fn<() => Response | Promise<Response>>()
const readRange = vi.fn<(params: URLSearchParams) => Response | Promise<Response>>()
const readMonthly = vi.fn<() => Response | Promise<Response>>()
const requests: { path: string; params: URLSearchParams; signal: AbortSignal }[] = []
const reads = (path: string) => requests.filter(request => request.path === path)
function expectRequest(path: string, params: Record<string, string>) {
  expect(Object.fromEntries(reads(path).at(-1)?.params ?? [])).toEqual({ ...params, device_id: 'Cutter01' })
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  vi.setSystemTime(new Date(`${today}T01:00:00Z`))
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  requests.length = 0
  readMonthly.mockImplementation(() => json(summary))
  readDaily.mockImplementation(() => json(task('daily')))
  readDay.mockImplementation(() => json({}))
  readRange.mockImplementation(params => json({
    task_report: { ...task('range'), period_start: params.get('start_date'), period_end: params.get('end_date') },
  }))
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel') && options?.method === 'POST') return json({})
    const path = url.pathname.replace('/api/v1/energy-report/', '')
    assert.ok(options?.signal)
    requests.push({ path, params: url.searchParams, signal: options.signal })
    if (path === 'day') return readDay()
    if (path === 'tasks') return readDaily()
    if (path === 'range') return readRange(url.searchParams)
    if (path === 'monthly-range') return readMonthly()
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
})
afterEach(() => {
  vi.useRealTimers()
  resetDeviceContext()
  reportCache.clear()
})

async function open(query: LocationQueryRaw = {}) {
  let report: ReturnType<typeof useEnergyReportQuery> | undefined
  const page = { setup() {
    report = useEnergyReportQuery()
    return () => null
  } }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/equipment', name: 'equipment-report', component: page },
    { path: '/other', component: { render: () => null } },
  ] })
  await router.push({ name: 'equipment-report', query })
  const wrapper = mount({
    render: () => h(RouterView, {}, { default: ({ Component }: { Component?: VNode }) => h(KeepAlive, {}, { default: () => Component }) }),
  }, { global: { plugins: [router] } })
  await flushPromises()
  assert.ok(report)
  return { report, router, wrapper }
}

test('month summary can finish independently, and a failed daily read can be retried explicitly', async () => {
  const pending = deferred<Response>()
  readDaily.mockReturnValueOnce(pending.promise)
  const { report } = await open()
  expect(report.taskDay.value).toBeNull()
  expect(report.monthlyReport.value).toEqual(summary)
  expect(report.summaryLoading.value).toBe(false)
  expect(report.loading.value).toBe(true)
  pending.reject(new Error('source offline'))
  await flushPromises()
  expect(report.error.value).toBe('source offline')
  await report.retryReport()
  expectRequest('tasks', { report_date: today, refresh: 'true' })
  expect(report.taskDay.value?.analysis_source_version).toBe('daily')
  expect(report.error.value).toBe('')
})

test('a dated link shows its range without waiting for today or the monthly summary', async () => {
  const pending = deferred<Response>()
  const meter = deferred<Response>()
  readMonthly.mockReturnValueOnce(pending.promise)
  readDay.mockReturnValueOnce(meter.promise)
  const { report, router } = await open(range)
  expect(reads('tasks')).toHaveLength(0)
  expect(reads('range')).toHaveLength(1)
  expectRequest('range', { start_date: range.start, end_date: range.end })
  expect(report.taskDay.value?.period_start).toBe(range.start)
  expect(report.loading.value).toBe(false)
  expect(report.summaryLoading.value).toBe(true)
  const { signal } = reads('monthly-range')[0]

  await router.push({ name: 'equipment-report', query: { start: '2026-09-03', end: '2026-09-04' } })
  await flushPromises()
  expect(report.taskDay.value?.period_start).toBe('2026-09-03')
  expect(signal.aborted).toBe(false)
  pending.resolve(json(summary))
  await flushPromises()
  expect(report.monthlyReport.value).toEqual(summary)
  expect(report.summaryLoading.value).toBe(false)
  meter.resolve(json({}))
  await flushPromises()
})

test('retry on a failed dated link keeps the explicit range even when it is today', async () => {
  readRange.mockReturnValueOnce(outage('区间查询失败'))
  const { report } = await open({ start: today, end: today })
  expect(report.error.value).toBe('区间查询失败')
  expect(reads('range')).toHaveLength(1)
  await report.retryReport()
  expect(reads('tasks')).toHaveLength(0)
  expectRequest('range', { start_date: today, end_date: today, refresh: 'true' })
  expect(report.taskDay.value?.period_start).toBe(today)
})

test('the default production date is today and midnight clears cached rows while loading the new day', async () => {
  const { report, router } = await open()
  expect(report.taskDay.value?.period_end).toBe(today)
  expect(report.taskDay.value?.records).toEqual([])
  await router.push('/other')
  vi.setSystemTime(new Date('2026-11-01T01:00:00Z'))
  const pending = deferred<Response>()
  readDaily.mockReturnValueOnce(pending.promise)
  await router.push('/equipment')
  await flushPromises()
  expect(report.loading.value).toBe(true)
  expect(report.taskDay.value).toBeNull()
  expectRequest('tasks', { report_date: '2026-11-01' })
  pending.resolve(json(task('new-day')))
  await flushPromises()
  expect(report.taskDay.value).toMatchObject({ analysis_source_version: 'new-day', period_end: '2026-11-01', records: [] })
  expect(report.loading.value).toBe(false)
})

test('daily polls retain edited dates and abort a late read when the component leaves', async () => {
  readDaily.mockReturnValueOnce(json(task('stale', true))).mockReturnValueOnce(json(task('refreshed', true)))
  const { report, wrapper } = await open()
  report.periodStart.value = '2026-09-15'
  await tick()
  expect(reads('tasks')).toHaveLength(2)
  expectRequest('tasks', { report_date: today })
  expect(report.taskDay.value?.analysis_source_version).toBe('refreshed')
  expect(report.periodStart.value).toBe('2026-09-15')
  expect(report.appliedPeriodStart.value).toBe('2026-10-27')
  const pending = deferred<Response>()
  readDaily.mockReturnValueOnce(pending.promise)
  await tick()
  const signal = reads('tasks').at(-1)?.signal
  wrapper.unmount()
  expect(signal?.aborted).toBe(true)
  pending.resolve(json(task('late')))
  await tick()
  expect(report.taskDay.value?.analysis_source_version).toBe('refreshed')
  expect(reads('tasks')).toHaveLength(3)
})

test('explicit range analysis refresh retains the applied dates, separately refreshes the monthly summary and polls the range', async () => {
  const { report } = await open(range)
  report.periodStart.value = '2026-09-15'
  readRange.mockReturnValueOnce(json({ task_report: task('preparing', true) }))
    .mockReturnValueOnce(json({ task_report: task('updated') }))
  await report.refreshAnalysisReport()
  expectRequest('range', { start_date: range.start, end_date: range.end, refresh: 'true' })
  expectRequest('monthly-range', { start_date: '2025-11-01', end_date: today, refresh: 'true' })
  await tick()
  expectRequest('range', { start_date: range.start, end_date: range.end })
  expect(report.taskDay.value?.analysis_source_version).toBe('updated')
  expect(report.periodStart.value).toBe('2026-09-15')
  expect(report.appliedPeriodStart.value).toBe(range.start)
  await tick()
  expect(reads('range')).toHaveLength(3)
})

test('reactivation retains same-day records through a failed refresh', async () => {
  const { report, router } = await open()
  reportCache.clear()
  const pending = deferred<Response>()
  readDaily.mockReturnValueOnce(pending.promise)
  await router.push('/other')
  await router.push('/equipment')
  await flushPromises()
  expect(report.loading.value).toBe(true)
  expect(report.taskDay.value?.analysis_source_version).toBe('daily')
  pending.reject(new Error('后台读取失败'))
  await flushPromises()
  expect(report.taskDay.value?.analysis_source_version).toBe('daily')
  expect(report.loading.value).toBe(false)
  expect(report.error.value).toBe('后台读取失败')
})
