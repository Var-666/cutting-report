// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { afterEach, test, vi } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import * as Vue from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { getProductionOverview, overviewPeriod } from '@/api/productionOverview.ts'
import type { ProductionOverview } from '@/api/productionOverview'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext.ts'
import { reportCache } from '@/api/reportCache.ts'
import { REPORT_POLL_INTERVAL } from '@/api/reportRequests.ts'
import ProductionOverviewCard from '@/components/home/ProductionOverviewCard.vue'
import { renderComponent } from '../../fixtures/vue-component-helpers.mjs'
import { useProductionOverview } from '@/composables/useProductionOverview'
import type { OverviewRow } from '@/composables/useProductionOverview'
import { cuttingLine, deferred, weldingLine } from '../../fixtures/type-fixtures'

enableAutoUnmount(afterEach)

const lines = [
  { ...cuttingLine('c1'), name: '切割一线', source_key: 'sql' },
  { ...cuttingLine('c2'), name: '切割二线', source_key: 'sql' },
  { ...weldingLine('w1'), name: '焊接一线', source_key: 'mysql' },
  { ...weldingLine('w2'), name: '焊接二线', source_key: 'mysql' },
]
const cutoff = '2026-11-17T08:00:00+08:00'
const data = (changes: Partial<ProductionOverview> = {}): ProductionOverview => ({
  metrics: [{ title: '任务数', value: 0, unit: '项', precision: 0 }],
  dataAsOf: cutoff, timezone: 'Asia/Shanghai', stale: false, refreshing: false,
  refreshFailed: false, empty: true, preparing: false, ...changes,
})
const response = (payload: unknown) => Response.json({ success: true, data: payload })
const outage = (detail: string) => Response.json({ detail }, { status: 500 })
const flush = async () => { await Vue.nextTick(); await new Promise(setImmediate) }
afterEach(() => {
  vi.useRealTimers()
  reportCache.clear()
  resetDeviceContext()
})

test('month bounds cover leap years and year changes', () => {
  assert.deepEqual(overviewPeriod('2024-02'), { start: '2024-02-01', end: '2024-02-29' })
  assert.deepEqual(overviewPeriod('2026-12'), { start: '2026-12-01', end: '2026-12-31' })
})

test('overview reads explicit lines independently of selection and isolates same-source caches', async () => {
  vi.useFakeTimers({ toFake: ['Date'], now: 0 })
  vi.resetModules()
  const context = await import('@/api/deviceContext')
  const { getProductionOverview: read } = await import('@/api/productionOverview')
  context.setDeviceCatalog({ default_device_id: 'w1', items: lines })
  const calls: { url: URL; target: string }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const target = new Headers(options?.headers).get('X-Production-Line')
    assert.ok(target)
    calls.push({ url: new URL(String(url), 'http://test'), target })
    if (target.startsWith('c')) return response({ current_month_total: { task_count: target === 'c1' ? 11 : 22, cut_length_m: 12, work_time_seconds: 7200 }, snapshot: { data_as_of: '2026-11-17', stale: false, refreshing: false } })
    return response({ summary: { job_count: target === 'w1' ? 33 : 44, weld_length_m: 45, working_hours: 6 }, meta: { timezone: 'Asia/Tokyo', calculated_at: '2026-11-17', report_data: { data_as_of: '2026-11-16', stale: false, refreshing: false, refresh_failed: false } } })
  })
  const values = await Promise.all(lines.map(line => read(line, '2026-11', new AbortController().signal, true)))
  assert.deepEqual(values.map(value => value.metrics[0].value), [11, 22, 33, 44])
  assert.equal(values[0].metrics[2].value, 2)
  assert.equal(context.getDeviceId(), 'w1')
  for (const call of calls.filter(call => call.target.startsWith('c'))) assert.equal(call.url.searchParams.get('device_id'), call.target)
  for (const call of calls.filter(call => call.target.startsWith('w'))) {
    assert.equal(call.url.searchParams.get('start'), '2026-11-01')
    assert.equal(call.url.searchParams.get('end'), '2026-11-30')
    assert.equal(call.url.searchParams.has('refresh'), false, 'polling must not force another source refresh')
  }
  assert.equal(values[2].dataAsOf, '2026-11-16')
  assert.equal(values[2].timezone, 'Asia/Tokyo')
  assert.equal(values[2].refreshFailed, false)
  await read(lines[0], '2026-11', new AbortController().signal)
  assert.equal(calls.length, 4)
  vi.setSystemTime(3001)
  await Promise.all(lines.map(line => read(line, '2026-11', new AbortController().signal)))
  assert.equal(calls.length, 4, 'cutting and welding both retain the five-minute browser cache')
  vi.setSystemTime(300000)
  await Promise.all(lines.map(line => read(line, '2026-11', new AbortController().signal)))
  assert.equal(calls.length, 8, 'both line types expire at the same five-minute boundary')
})

test('a missing cutting snapshot is preparing rather than a month with zero production', async t => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => response({ current_month_total: { task_count: 0, cut_length_m: 0, work_time_seconds: 0 }, snapshot: { data_as_of: null, stale: true, refreshing: true } }))
  const value = await getProductionOverview(lines[0], '2026-11', new AbortController().signal)
  assert.equal(value.empty, false)
  assert.equal(value.preparing, true)
  assert.ok(value.metrics.every(metric => metric.value === null))
})

test('overview never presents welding generation time as the snapshot cutoff', async t => {
  let meta: { timezone: string; calculated_at: string; report_data: { stale: boolean } | null } = {
    timezone: 'Asia/Tokyo', calculated_at: '2026-11-17T08:00:00+09:00', report_data: { stale: true },
  }
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => response({ summary: { job_count: 0, weld_length_m: null }, meta }))
  const signal = new AbortController().signal
  const historical = await getProductionOverview(lines[2], '2026-11', signal, true)
  assert.equal(historical.dataAsOf, null)
  assert.equal(historical.calculatedAt, null)
  assert.equal(historical.empty, true)
  assert.deepEqual(historical.metrics.slice(0, 2).map(metric => metric.value), [0, null])
  meta = { ...meta, report_data: null }
  const generated = await getProductionOverview(lines[2], '2026-11', signal, true)
  assert.equal(generated.dataAsOf, null)
  assert.equal(generated.calculatedAt, meta.calculated_at)
})

type OverviewRead = { line: string; month: string; signal: AbortSignal; refresh: boolean }

function snapshot(read: OverviewRead, changes: { dataAsOf?: string; refreshing?: boolean } = {}) {
  const freshness = { data_as_of: changes.dataAsOf ?? cutoff, refreshing: changes.refreshing ?? false, stale: changes.refreshing ?? false }
  return read.line.startsWith('w')
    ? response({ summary: { job_count: 0, weld_length_m: 0, working_hours: 0 }, meta: { timezone: 'Asia/Tokyo', report_data: freshness } })
    : response({ current_month_total: { task_count: 0, cut_length_m: 0, work_time_seconds: 0 }, snapshot: freshness })
}

function hold(read: OverviewRead) {
  const pending = deferred<Response>()
  return {
    ...read,
    promise: pending.promise,
    resolve: (changes?: Parameters<typeof snapshot>[1]) => pending.resolve(snapshot(read, changes)),
    reply: pending.resolve,
    reject: pending.reject,
  }
}

function mountOverview(read: (request: OverviewRead) => Response | Promise<Response>, initial = lines) {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  vi.setSystemTime(new Date('2026-11-17T01:00:00Z'))
  setDeviceCatalog({ default_device_id: 'c1', items: lines })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://test')
    if (url.pathname.endsWith('/cancel') && init?.method === 'POST') return response({})
    const line = new Headers(init?.headers).get('X-Production-Line')
    const month = url.searchParams.get('report_month') ?? url.searchParams.get('start')?.slice(0, 7)
    assert.ok(line && month && init?.signal)
    return read({ line, month, signal: init.signal, refresh: url.searchParams.get('refresh') === 'true' })
  })
  const items = Vue.ref(initial)
  let overview: ReturnType<typeof useProductionOverview> | undefined
  const wrapper = mount({ setup() { overview = useProductionOverview(() => items.value); return () => null } })
  assert.ok(overview)
  return { ...overview, items, close: () => wrapper.unmount() }
}

test('overview limits concurrency, skips disabled lines and retains results after a failed retry', async () => {
  let running = 0
  let maximum = 0
  const pending: ReturnType<typeof hold>[] = []
  const state = mountOverview(read => {
    running += 1
    maximum = Math.max(maximum, running)
    const request = hold(read)
    pending.push(request)
    return request.promise.finally(() => { running -= 1 })
  })
  try {
    await flush()
    assert.equal(pending.length, 2)
    pending[0].resolve(); await flush()
    assert.equal(pending.length, 3)
    pending[1].reply(outage('二线不可用')); await flush()
    pending[2].reply(Response.json({ detail: '报表正在准备' }, { status: 503, headers: { 'X-Welding-Error': 'snapshot_refresh_busy' } }))
    await flush()
    assert.equal(state.rows.value[2].preparing, true)
    pending[3].resolve(); await flush()
    await vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL)
    pending[4].resolve(); await flush()
    assert.equal(maximum, 2)
    assert.equal(state.rows.value[1].error, '二线不可用')
    assert.equal(state.rows.value[0].data?.metrics[0].value, 0)
    state.refresh('c1')
    state.refresh('c1')
    await flush()
    assert.equal(pending.length, 6, 'rapid re-clicks do not enqueue another refresh')
    pending[5].reply(outage('重试失败')); await flush()
    assert.equal(state.rows.value[0].data?.dataAsOf, cutoff)
    assert.equal(state.rows.value[0].error, '重试失败')
    state.refresh('c1'); await flush()
    pending[6].reject(Object.assign(new Error('请求已取消'), { name: 'AbortError' })); await flush()
    assert.equal(state.rows.value[0].error, '')
    assert.ok(state.rows.value[0].data)
    state.items.value = [{ ...lines[0], enabled: false }]; await flush()
    assert.equal(state.rows.value[0].loading, false)
    assert.equal(pending.length, 7)
  } finally { state.close() }
})

test('catalog changes cancel only the affected row and ignore a late result after rebinding', async () => {
  const pending: ReturnType<typeof hold>[] = []
  const state = mountOverview(read => {
    const request = hold(read)
    pending.push(request)
    return request.promise
  }, lines.slice(0, 2))
  try {
    await flush()
    pending[0].resolve()
    await flush()
    const retained = state.rows.value[0].data
    const old = pending[1]
    state.items.value = [{ ...lines[0], name: '切割更名' }, { ...lines[1], source_key: 'replacement' }]
    await flush()
    assert.equal(state.rows.value[0].data, retained)
    assert.equal(state.rows.value[0].line.name, '切割更名')
    assert.equal(old.signal.aborted, true)
    assert.equal(state.rows.value[1].line.source_key, 'replacement')
    const newest = pending.at(-1)
    assert.ok(newest && newest !== old)
    assert.equal(newest.refresh, false)
    newest.resolve({ dataAsOf: '2026-11-18T08:00:00+08:00' })
    await flush()
    old.resolve({ dataAsOf: '2026-11-01T08:00:00+08:00' })
    await flush()
    assert.equal(state.rows.value[1].data?.dataAsOf, '2026-11-18T08:00:00+08:00')
    assert.equal(pending.filter(call => call.line === 'c1').length, 1)
  } finally { state.close() }
})

test('a second global refresh cannot restart a completed line while the first batch is active', async () => {
  const pending: ReturnType<typeof hold>[] = []
  const state = mountOverview(read => {
    if (!read.refresh) return snapshot(read)
    const request = hold(read)
    pending.push(request)
    return request.promise
  })
  try {
    await flush()
    state.refresh()
    assert.equal(state.refreshingAll.value, true)
    await flush()
    pending[0].resolve()
    await flush()
    state.refresh()
    pending[1].resolve(); await flush()
    pending[2].resolve(); pending[3].resolve(); await flush()
    assert.deepEqual(pending.map(call => call.line), lines.map(line => line.id))
    assert.equal(state.refreshingAll.value, false)
  } finally { state.close() }
})

test('polling is bounded, stops on errors and cancels on leaving or a new month', async () => {
  const calls: OverviewRead[] = []
  let fail = false
  const state = mountOverview(read => {
    calls.push(read)
    return fail ? outage('源查询失败') : snapshot(read, { refreshing: true })
  }, [lines[0]])
  try {
    await flush()
    const reads = calls.length
    await vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL * 75)
    assert.equal(calls.length, reads + 75)
    assert.equal(state.rows.value[0].error, '已停止自动检查，请重试。')
    fail = true; state.refresh('c1'); await flush()
    const failedReads = calls.length
    await vi.advanceTimersByTimeAsync(REPORT_POLL_INTERVAL)
    assert.equal(calls.length, failedReads)
    vi.setSystemTime(new Date('2026-12-01T01:00:00Z'))
    await vi.advanceTimersByTimeAsync(60_000)
    assert.equal(state.month.value, '2026-12')
    assert.equal(calls.at(-1)?.month, '2026-12')
    assert.equal(state.rows.value[0].data, null)
  } finally { state.close() }
  vi.useRealTimers()
  reportCache.clear()
  const pending: ReturnType<typeof hold>[] = []
  const leaving = mountOverview(read => {
    const request = hold(read)
    pending.push(request)
    return request.promise
  })
  await flush()
  assert.equal(pending.length, 2)
  leaving.close()
  assert.ok(pending.every(call => call.signal.aborted))
  pending.forEach(call => call.resolve()); await flush()
  assert.ok(leaving.rows.value.every(row => row.data === null))
})

test('overview cards render disabled, loading, preparing, empty and retained failure states', async () => {
  setActivePinia(createPinia())
  const row: OverviewRow = { line: lines[0], data: null, loading: false, preparing: false, error: '' }
  const cases: [Partial<OverviewRow>, string][] = [
    [{}, '尚未读取生产数据'],
    [{ line: { ...lines[0], enabled: false } }, '产线未启用'],
    [{ loading: true }, '正在读取本月生产数据'],
    [{ loading: true, preparing: true }, '生产数据准备中'],
    [{ error: '源库不可用' }, '生产数据读取失败'],
    [{ data: data() }, '本月暂无生产记录'],
    [{ data: data({ preparing: true, empty: false, refreshing: true }) }, '生产数据准备中'],
    [{ data: data({ stale: true }) }, '历史结果待更新'],
    [{ data: data({ metrics: [{ title: '任务数', value: null, unit: '项', precision: 0 }], empty: false, stale: true, refreshFailed: true, refreshing: true }), error: '失败' }, '刷新失败'],
  ]
  for (const [changes, expected] of cases) {
    const html = await renderComponent(ProductionOverviewCard, { row: { ...row, ...changes } })
    assert.ok(html.includes(expected), expected)
    for (const detail of ['统计截止', '统计生成', '统计时区', '保留上次结果']) assert.ok(!html.includes(detail), detail)
    if (changes.error && !changes.data) assert.ok(!html.includes('任务数：0'))
    if (changes.data?.preparing) assert.ok(!html.includes('任务数：0'))
    if (changes.error && changes.data) {
      assert.ok(html.includes('任务数：暂无数据'))
      for (const status of ['历史结果待更新', '后台更新中', '生产数据读取失败']) assert.ok(!html.includes(status), status)
    }
  }
  const healthy = await renderComponent(ProductionOverviewCard, { row: {
    ...row, data: data({ empty: false, calculatedAt: '2026-11-17T08:00:00+08:00' }),
  } })
  assert.ok(healthy.includes('role="status"'))
  assert.ok(healthy.includes('统计生成 2026年11月17日 08:00:00'))
})
