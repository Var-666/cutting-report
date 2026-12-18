// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import { reportCache } from '@/api/reportCache'
import { REPORT_POLL_INTERVAL } from '@/api/reportRequests'
import { useLeadershipReportQuery } from '@/composables/useLeadershipReportQuery'
import { cuttingLine, deferred } from '../../fixtures/type-fixtures'

const monthly = vi.fn<() => Response | Promise<Response>>()
const range = vi.fn<() => Response | Promise<Response>>()
const requests: { url: URL; signal: AbortSignal }[] = []
const monthlyReads = () => requests.filter(request => request.url.searchParams.has('report_month'))
const rangeReads = () => requests.filter(request => request.url.searchParams.has('start_date'))
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  vi.setSystemTime(new Date(`${date}T01:00:00Z`))
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  requests.length = 0
  monthly.mockReset()
  range.mockReset()
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel') && options?.method === 'POST') return Response.json({})
    assert.equal(url.pathname, '/api/v1/leadership-report')
    assert.ok(options?.signal)
    requests.push({ url, signal: options.signal })
    return url.searchParams.has('report_month') ? monthly() : range()
  })
})
afterEach(() => {
  vi.useRealTimers()
  resetDeviceContext()
  reportCache.clear()
})

const date = '2026-10-27'
const report = (version: string, refreshing = false) => ({
  analysis_source_version: version, snapshot: { data_as_of: date, refreshing }, comparison_metrics: {}, daily_records: [], monthly_records: [],
})
const response = (data: ReturnType<typeof report>) => Response.json({ success: true, data })
const tick = () => vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL)

async function prepare(snapshot = report('initial', true)) {
  monthly.mockReturnValueOnce(response(snapshot))
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { name: 'leadership-report', path: '/leadership', component: { render: () => null } },
  ] })
  await router.push('/leadership')
  const pageActive = ref(true)
  const query = useLeadershipReportQuery({
    route: router.currentRoute.value, router, today: date, routeRange: null, pageActive, renderCharts() {},
  })
  await query.loadDefaultReport()
  return { query, pageActive, router }
}

test('a cancelled snapshot timer cannot take over a foreground query even for the same period', async () => {
  const clock = vi.spyOn(window, 'setTimeout')
  const { query } = await prepare()
  const stale = clock.mock.calls.filter(([, delay]) => delay === REPORT_POLL_INTERVAL).at(-1)?.[0]
  assert.ok(typeof stale === 'function')
  const foreground = deferred<Response>()
  range.mockReturnValueOnce(foreground.promise)
  const pending = query.loadReport()
  await stale()
  expect(monthlyReads()).toHaveLength(1)
  expect(rangeReads()).toHaveLength(1)
  expect(rangeReads()[0].signal.aborted).toBe(false)
  foreground.resolve(response(report('foreground')))
  await pending
  expect(query.report.value?.analysis_source_version).toBe('foreground')
  expect(query.refreshLoading.value).toBe(false)
  expect(query.loading.value).toBe(false)
})

test('a background refresh that resolves after the foreground query cannot replace its result', async () => {
  const { query } = await prepare()
  const background = deferred<Response>()
  monthly.mockReturnValueOnce(background.promise)
  await tick()
  expect(monthlyReads()).toHaveLength(2)
  const { url, signal } = monthlyReads()[1]
  expect(url.searchParams.get('refresh')).toBeNull()
  query.periodStart.value = '2026-09-03'
  query.periodEnd.value = '2026-09-04'
  range.mockReturnValueOnce(response(report('new-period')))
  await query.loadReport()
  expect(signal.aborted).toBe(true)
  background.resolve(response(report('obsolete', true)))
  await vi.advanceTimersByTimeAsync(0)
  expect(query.report.value?.analysis_source_version).toBe('new-period')
  expect(query.loading.value).toBe(false)
  expect(query.refreshLoading.value).toBe(false)
})

test('poll failure keeps the current snapshot; retry re-reads it and leaving aborts the next poll', async () => {
  const { query, pageActive } = await prepare()
  monthly.mockReturnValueOnce(Response.json({ detail: 'refresh unavailable' }, { status: 500 }))
  await tick()
  expect(query.error.value).toBe('refresh unavailable')
  expect(query.report.value?.analysis_source_version).toBe('initial')
  expect(query.refreshLoading.value).toBe(false)
  monthly.mockReturnValueOnce(response(report('retry', true)))
  await query.retryReport()
  expect(monthlyReads().at(-1)?.url.searchParams.get('refresh')).toBe('true')
  expect(query.error.value).toBe('')
  const late = deferred<Response>()
  monthly.mockReturnValueOnce(late.promise)
  await tick()
  const signal = monthlyReads().at(-1)?.signal
  pageActive.value = false
  query.cancelReportRequest()
  expect(signal?.aborted).toBe(true)
  late.resolve(response(report('after-leave', true)))
  await tick()
  expect(query.report.value?.analysis_source_version).toBe('retry')
  expect(monthlyReads()).toHaveLength(4)
})

test('a cached leadership report keeps its data through failure and follows the new month on recovery', async () => {
  const retained = report('cached')
  const { query } = await prepare(retained)
  reportCache.clear()
  const pending = deferred<Response>()
  monthly.mockReturnValueOnce(pending.promise)
  const refresh = query.refreshCachedReport()
  expect(query.loading.value).toBe(true)
  expect(query.report.value).toEqual(retained)
  pending.resolve(Response.json({ detail: '后台读取失败' }, { status: 500 }))
  await refresh
  expect(query.report.value).toEqual(retained)
  expect(query.error.value).toBe('后台读取失败')
  expect(query.loading.value).toBe(false)
  vi.setSystemTime(new Date('2026-11-01T01:00:00Z'))
  monthly.mockReturnValueOnce(response(report('next-month')))
  await query.refreshCachedReport()
  expect(monthlyReads().at(-1)?.url.searchParams.get('report_month')).toBe('2026-11')
  expect(query.appliedPeriodStart.value).toBe('2026-11-01')
  expect(query.appliedPeriodEnd.value).toBe('2026-11-01')
  expect(query.monthlyPeriodStart.value).toBe('2025-12-01')
  expect(query.monthlyPeriodEnd.value).toBe('2026-11-01')
  expect(query.report.value?.analysis_source_version).toBe('next-month')
})

test('after a cold failure, retry requests a fresh monthly snapshot', async () => {
  monthly.mockReturnValueOnce(Response.json({ detail: 'cold source failed' }, { status: 500 }))
  const { query } = await prepare(report('recovered'))
  expect(query.report.value).toBeNull()
  expect(query.error.value).toBe('cold source failed')
  await query.retryReport()
  expect(monthlyReads().at(-1)?.url.searchParams.get('refresh')).toBe('true')
  expect(query.report.value?.analysis_source_version).toBe('recovered')
  expect(query.error.value).toBe('')
})
