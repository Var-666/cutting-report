import assert from 'node:assert/strict'
import { test, vi } from 'vitest'
import { deferred } from '../../fixtures/type-fixtures'
import { createReportCache } from '@/api/reportCache.ts'

test('server expiry bounds every statistics browser cache', async () => {
  let now = Date.parse('2026-11-19T02:00:00Z')
  let calls = 0
  vi.spyOn(Date, 'now').mockImplementation(() => now)
  const cache = createReportCache()
  const load = async () => ({ meta: { report_data: { expires_at: '2026-11-19T02:00:30Z', stale: false } }, count: ++calls })
  await cache.read('statistics', load, { ttl: 300000 })
  now += 29999
  assert.equal((await cache.read('statistics', load, { ttl: 300000 })).count, 1)
  now += 1
  assert.equal((await cache.read('statistics', load, { ttl: 300000 })).count, 2)
})

test('preparing, stale, refreshing and failed statistics cannot become five-minute cache hits', async () => {
  for (const flag of ['preparing', 'stale', 'refreshing', 'refresh_failed']) {
    const cache = createReportCache()
    let calls = 0
    const load = async () => ({ meta: { report_data: { [flag]: true } }, count: ++calls })
    await cache.read(flag, load, { ttl: 300000 })
    assert.equal((await cache.read(flag, load, { ttl: 300000 })).count, 2, flag)
  }
})

test('expired previews are scoped, marked stale and replaced by one shared read', async () => {
  let now = 0
  vi.spyOn(Date, 'now').mockImplementation(() => now)
  const cache = createReportCache()
  const first = { count: 1, meta: { report_data: { stale: false } } }
  const pending = deferred<typeof first>()
  const shown: (typeof first)[] = []
  const options = { ttl: 100, cacheScope: 'a', onCached: (row: typeof first) => shown.push(row) }
  await cache.read('day', async () => first, options)
  now = 101
  const preload = cache.read('day', () => pending.promise, { ttl: 100, cacheScope: 'a' })
  const page = cache.read('day', () => assert.fail('duplicate'), options)
  assert.deepEqual(shown, [{ count: 1, meta: { report_data: { stale: true } } }])
  assert.equal(first.meta.report_data.stale, false)
  await cache.read('day', async () => first, { ...options, cacheScope: 'b' })
  await cache.read('other', async () => first, options)
  pending.resolve({ ...first, count: 2 })
  assert.equal((await page).count, 2)
  assert.equal((await preload).count, 2)
  now += 201
  await cache.read('day', async () => first, options)
  assert.equal(shown.length, 1)
})

test('shared business caches do not change with the selected production line', async () => {
  let selected = 'cutting'
  const cache = createReportCache({ scope: () => selected })
  await cache.read('pdm', async () => 1, { cacheScope: '@pdm-statistics' })
  selected = 'welding'
  assert.equal(await cache.read('pdm', () => assert.fail('shared scope missed'), { cacheScope: '@pdm-statistics' }), 1)
})

test('shares inflight requests and cached data, separates keys and expires results', async () => {
  let now = 0
  let calls = 0
  vi.spyOn(Date, 'now').mockImplementation(() => now)
  const cache = createReportCache()
  const data = deferred<{ count: number }>()
  const load = () => { calls++; return data.promise }
  const a = cache.read('a', load, { ttl: 10 })
  const b = cache.read('a', load)
  data.resolve({ count: 7 })
  assert.equal(await a, await b)
  assert.equal(calls, 1)
  assert.equal(await cache.read('a', load), await a)
  assert.equal(calls, 1)
  await cache.read('b', load)
  now = 11
  await cache.read('a', load)
  assert.equal(calls, 3)
})

test('navigation abort cancels only that subscriber, preserving login prefetch', async () => {
  const cache = createReportCache()
  const data = deferred<number>()
  const controller = new AbortController()
  let signal: AbortSignal | undefined
  const preload = cache.read('report', (s) => { signal = s; return data.promise })
  const page = cache.read('report', () => assert.fail('duplicate'), { signal: controller.signal })
  const rejected = assert.rejects(page, { name: 'AbortError' })
  controller.abort()
  await rejected
  assert.equal(signal?.aborted, false)
  data.resolve(42)
  assert.equal(await preload, 42)
  assert.equal(await cache.read('report', () => assert.fail('cache missed')), 42)
})

test('the final subscriber abort cancels the underlying request and stale data cannot win', async () => {
  const cache = createReportCache()
  const stale = deferred<string>()
  const controller = new AbortController()
  let requestSignal: AbortSignal | undefined
  const page = cache.read('report', (signal) => {
    requestSignal = signal
    return stale.promise
  }, { signal: controller.signal })
  const rejected = assert.rejects(page, { name: 'AbortError' })
  await Promise.resolve()
  controller.abort()
  await rejected
  assert.equal(requestSignal?.aborted, true)

  const latest = await cache.read('report', async () => 'latest')
  stale.resolve('stale')
  await Promise.resolve()
  assert.equal(latest, 'latest')
  assert.equal(await cache.read('report', () => assert.fail('latest result was overwritten')), 'latest')
})

test('force replaces an old preload and coalesces concurrent forced refreshes', async () => {
  const cache = createReportCache()
  const stale = deferred<string>()
  const fresh = deferred<string>()
  let oldSignal: AbortSignal | undefined
  const a = cache.read('report', (signal) => { oldSignal = signal; return stale.promise })
  const rejected = assert.rejects(a, { name: 'AbortError' })
  await Promise.resolve()
  const b = cache.read('report', () => fresh.promise, { force: true })
  const c = cache.read('report', () => assert.fail('duplicate force'), { force: true })
  assert.equal(oldSignal?.aborted, true)
  fresh.resolve('new')
  assert.equal(await b, 'new')
  assert.equal(await c, 'new')
  stale.resolve('old')
  await rejected
  assert.equal(await cache.read('report', () => assert.fail('stale cache')), 'new')
})

test('logout clears cached results and a late response cannot restore another account data', async () => {
  const cache = createReportCache()
  const stale = deferred<string>()
  const a = cache.read('report', () => stale.promise)
  const rejected = assert.rejects(a, { name: 'AbortError' })
  await Promise.resolve()
  cache.clear()
  assert.equal(await cache.read('report', async () => 'new user'), 'new user')
  stale.resolve('old user')
  await rejected
  assert.equal(await cache.read('report', () => assert.fail('late data cached')), 'new user')
})

test('failed requests can be retried and cache size is bounded', async () => {
  const cache = createReportCache({ limit: 2 })
  await assert.rejects(cache.read('a', () => { throw new Error('offline') }), /offline/)
  assert.equal(await cache.read('a', async () => 1), 1)
  await cache.read('b', async () => 2)
  await cache.read('c', async () => 3)
  assert.equal(await cache.read('a', async () => 4), 4)
})

test('invalidating a report group matches complete key segments across scopes', async () => {
  const cache = createReportCache()
  const files = ['cutting', 'files', 'project:1']
  const history = ['cutting', 'files-history', 'project:1']
  for (const cacheScope of ['one', 'two']) {
    await cache.read(files, async () => 'old', { cacheScope })
    await cache.read(history, async () => 'history', { cacheScope })
  }
  cache.invalidate('cutting', 'files')
  for (const cacheScope of ['one', 'two']) {
    assert.equal(await cache.read(files, async () => 'fresh', { cacheScope }), 'fresh')
    assert.equal(await cache.read(history, () => assert.fail('unrelated group evicted'), { cacheScope }), 'history')
  }
})

test('a write invalidates pending reads and late replies cannot overwrite the new result', async () => {
  const cache = createReportCache()
  const key = ['workshop', 'range', 'today']
  const stale = deferred<string>()
  const rejected = assert.rejects(cache.read(key, () => stale.promise), { name: 'AbortError' })
  cache.invalidate('workshop')
  assert.equal(await cache.read(key, async () => 'confirmed'), 'confirmed')
  stale.resolve('pending')
  await rejected
  assert.equal(await cache.read(key, () => assert.fail('unexpected reload')), 'confirmed')
})
