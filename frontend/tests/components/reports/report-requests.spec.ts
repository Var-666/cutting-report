// @vitest-environment jsdom
import { cuttingLine } from '../../fixtures/type-fixtures'
import assert from 'node:assert/strict'
import { afterEach, test, vi } from 'vitest'
import { readReport, reportLoader, pollReportUpdates, REPORT_POLL_LIMIT } from '@/api/reportRequests.ts'
import { reportCache } from '@/api/reportCache.ts'
import { pdmOverviewSource } from '@/api/pdmStatistics.ts'
import { analyzeReport } from '@/api/cutting.ts'
import { getEnergyRange } from '@/api/energy.ts'
import { resetDeviceContext, selectDevice, setDeviceCatalog } from '@/api/deviceContext.ts'

const flush = () => new Promise(setImmediate)
const busy = () => Object.assign(new Error('准备中'), { status: 503, code: 'snapshot_refresh_busy' })
afterEach(() => { vi.useRealTimers(); reportCache.clear(); resetDeviceContext() })

test('a device switch before the HTTP loader starts cannot place another line in the original cache', async t => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [
    cuttingLine('Cutter01'), cuttingLine('Cutter02'),
  ] })
  const calls: (string | null)[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const line = new Headers(options?.headers).get('X-Production-Line')
    assert.equal(new URL(String(url), 'http://test').searchParams.get('device_id'), line)
    calls.push(line)
    return Response.json({ success: true, data: { meta: { report_data: { line_id: line } } } })
  })
  const first = getEnergyRange('2026-11-19', '2026-11-19')
  selectDevice('Cutter02')
  assert.equal((await first)?.meta?.report_data?.line_id, 'Cutter01')
  assert.equal((await getEnergyRange('2026-11-19', '2026-11-19'))?.meta?.report_data?.line_id, 'Cutter02')
  selectDevice('Cutter01')
  assert.equal((await getEnergyRange('2026-11-19', '2026-11-19'))?.meta?.report_data?.line_id, 'Cutter01')
  assert.deepEqual(calls, ['Cutter01', 'Cutter02'])
})

test('PDM uses the shared HTTP preparation code and sends manual refresh only once', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const urls: URL[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    urls.push(new URL(String(url), 'http://test'))
    return urls.length === 1 ? Response.json({ detail: '准备中' }, { status: 503, headers: { 'X-Report-Error': 'snapshot_refresh_busy' } })
      : Response.json({ success: true, data: { equipment: null, drawing: null } })
  })
  const { source, lineId } = pdmOverviewSource()
  const pending = reportLoader(source, lineId, true)(new AbortController().signal)
  await flush()
  assert.equal(urls[0].searchParams.get('refresh'), 'true')
  vi.advanceTimersByTime(5000)
  assert.deepEqual(await pending, { equipment: null, drawing: null })
  assert.equal(urls.length, 2)
  assert.equal(urls[1].searchParams.has('refresh'), false)
})

test('background result polling continues through active retries and stops on a terminal failure', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const old = { meta: { report_data: { refreshing: true } }, count: 1 }
  const updated: typeof old[] = []
  const replies = [{ meta: { report_data: { refreshing: true, refresh_failed: true } }, count: 1 },
    { meta: { report_data: { refreshing: false } }, count: 2 }]
  const signal = new AbortController().signal
  const descriptor = { key: ['sample'], lineId: 'test', source: async () => replies.shift() ?? assert.fail('Unexpected poll') }
  const pending = pollReportUpdates(old, descriptor, value => updated.push(value), signal)
  assert.equal(updated.length, 0)
  vi.advanceTimersByTime(5000)
  await flush()
  assert.equal(updated[0].count, 1)
  vi.advanceTimersByTime(5000)
  await pending
  assert.equal(updated[1].count, 2)
  assert.equal(old.count, 1)
  await pollReportUpdates({ meta: { report_data: { refreshing: false, refresh_failed: true } } },
    { ...descriptor, source: async () => assert.fail('terminal failures must not continue polling') }, () => assert.fail(), signal)
})

test('only explicit refresh asks for source refresh and preparation polls never repeat it', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const modes: boolean[] = []
  const pending = readReport('preparing', async (_signal, refresh) => {
    modes.push(refresh)
    if (modes.length === 1) throw busy()
    return { result: 7 }
  }, { mode: 'refresh' })
  await flush()
  vi.advanceTimersByTime(4999)
  assert.deepEqual(modes, [true])
  vi.advanceTimersByTime(1)
  assert.deepEqual(await pending, { result: 7 })
  assert.deepEqual(modes, [true, false])
  for (const mode of ['read', 'reload', 'poll'] as const) {
    await readReport(mode, async (_signal, refresh) => { assert.equal(refresh, false); return {} }, { mode })
  }
})

test('preparation is bounded to 75 five-second waits', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  let calls = 0
  const pending = readReport('bounded', async () => { calls++; throw busy() })
  const rejected = assert.rejects(pending, { status: 503, code: 'snapshot_refresh_busy', message: '报表读取超时，请重试。' })
  for (let attempt = 0; attempt < REPORT_POLL_LIMIT; attempt++) {
    await flush()
    vi.advanceTimersByTime(5000)
  }
  await rejected
  assert.equal(calls, 76)
})

test('a shared preparation notice reaches active readers including late subscribers', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  let calls = 0
  const load = async () => {
    if (++calls < 3) throw busy()
    return { ready: true }
  }
  const preload = readReport('shared-preparation', load)
  const abandoned = new AbortController()
  const cancelledNotice = vi.fn()
  const cancelled = readReport('shared-preparation', load, { signal: abandoned.signal, onPreparing: cancelledNotice })
  const rejection = assert.rejects(cancelled, { name: 'AbortError' })
  abandoned.abort()
  const pageNotice = vi.fn()
  const page = readReport('shared-preparation', load, { onPreparing: pageNotice })
  await rejection
  await flush()
  assert.equal(pageNotice.mock.calls.length, 1)
  assert.equal(cancelledNotice.mock.calls.length, 0)
  const lateNotice = vi.fn()
  const late = readReport('shared-preparation', load, { onPreparing: lateNotice })
  assert.equal(lateNotice.mock.calls.length, 1)
  await vi.advanceTimersByTimeAsync(10_000)
  assert.deepEqual(await Promise.all([preload, page, late]), Array(3).fill({ ready: true }))
  assert.equal(calls, 3)
  assert.equal(pageNotice.mock.calls.length, 1)
  assert.equal(lateNotice.mock.calls.length, 1)
})

test('cancellation clears the shared preparation wait and source failures do not retry', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const controller = new AbortController()
  let calls = 0
  const pending = readReport('cancel', async () => { calls++; throw busy() }, { signal: controller.signal })
  const rejected = assert.rejects(pending, { name: 'AbortError' })
  await flush()
  controller.abort()
  await rejected
  vi.advanceTimersByTime(5000)
  await flush()
  assert.equal(calls, 1)
  await assert.rejects(readReport('source', async () => {
    calls++
    throw Object.assign(new Error('源库暂不可用'), { status: 503, code: 'source_unavailable' })
  }), /源库暂不可用/)
  assert.equal(calls, 2)
})

test('report reads wait for temporary HTTP capacity errors and cap retries', async t => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const calls: (string | null)[] = []
  const headers = ['X-SQL-Resource-Error', 'X-Workload-Error', 'X-Report-Error']
  const codes = ['queue_timeout', 'queue_full', 'snapshot_queue_full']
  vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    const index = calls.length
    calls.push(new URL(String(url), 'http://test').searchParams.get('refresh'))
    return Response.json({ detail: '队列繁忙' }, { status: 503, headers: { [headers[index]]: codes[index], 'Retry-After': '1' } })
  })
  const { source, lineId } = pdmOverviewSource()
  const pending = reportLoader(source, lineId, true)(new AbortController().signal)
  const rejected = assert.rejects(pending, { status: 503, message: '队列繁忙' })
  for (let i = 0; i < 2; i++) {
    await flush()
    vi.advanceTimersByTime(5000)
  }
  await rejected
  assert.deepEqual(calls, ['true', 'true', 'true'], 'queue rejection has not accepted the refresh')
})

test('analysis waits only for pending report inputs and stops on model errors or device changes', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01'), cuttingLine('Cutter02')] })
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
    Response.json({ detail: '准备中' }, { status: 503, headers: { 'X-Report-Error': 'snapshot_refresh_busy' } }))
  const payload = { reportType: 'workshop', reportDate: '2026-11-03', force: true } as const
  const pending = analyzeReport(payload)
  await flush()
  fetch.mockResolvedValueOnce(Response.json({ success: true, data: { overview: 'ok' } }))
  await vi.advanceTimersByTimeAsync(5000)
  assert.equal((await pending).overview, 'ok')
  assert.equal(fetch.mock.calls.length, 2)
  assert.equal(fetch.mock.calls[0][1]?.body, fetch.mock.calls[1][1]?.body)
  fetch.mockResolvedValueOnce(Response.json({ detail: '模型超时' }, { status: 503 }))
  await assert.rejects(analyzeReport(payload), { status: 503 })
  const switched = assert.rejects(analyzeReport(payload), { name: 'AbortError' })
  await flush()
  selectDevice('Cutter02')
  await vi.advanceTimersByTimeAsync(5000)
  await switched
  assert.equal(fetch.mock.calls.length, 4)
})
