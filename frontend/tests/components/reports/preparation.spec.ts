import { afterEach, expect, test, vi } from 'vitest'
import { getLeadershipRange } from '@/api/cutting'
import { resetAppState } from '../../fixtures/appState'
import { setDeviceCatalog } from '@/state/deviceContext'
import { getPdmReport } from '@/api/pdmStatistics'
import { createPdmFilters } from '@/utils/pdmFilters'

afterEach(() => {
  resetAppState()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function preparing(retryAfter?: string) {
  const headers = new Headers({ 'X-Report-Error': 'snapshot_refresh_busy' })
  if (retryAfter) headers.set('Retry-After', retryAfter)
  return Response.json({ detail: '准备中' }, { status: 503, headers })
}

test('CSS 自定义筛选尽早取回结果，长任务逐步降低查询频率且不重复强制刷新', async () => {
  vi.useFakeTimers()
  const requests: { url: string; body: unknown; at: number }[] = []
  const start = Date.now()
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    requests.push({ url, body: JSON.parse(String(init.body)), at: Date.now() - start })
    return requests.length < 6 ? preparing('1') : Response.json({ success: true, data: { tables: [] } })
  })
  const filters = createPdmFilters()
  filters.startDate = '2026-10-12'
  filters.endDate = '2026-11-13'
  filters.equipment.levels = ['A']
  filters.equipment.responsiblePeople = []
  const result = getPdmReport(filters, new AbortController().signal, { mode: 'refresh' })
  await vi.advanceTimersByTimeAsync(13000)
  expect(requests.map(r => r.at)).toEqual([0, 1000, 2000, 4000, 8000, 13000])
  expect(requests[0].url).toContain('refresh=true')
  expect(requests[0].body).toMatchObject({
    start_date: filters.startDate, end_date: filters.endDate, equipment: { levels: ['A'], responsible_people: [] },
  })
  for (const request of requests.slice(1)) {
    expect(request.url).toBe('/api/v1/pdm-statistics/report')
    expect(request.body).toEqual(requests[0].body)
  }
  await expect(result).resolves.toEqual({ tables: [] })
})

test.each([
  ['1', 1000], [undefined, 5000], ['5', 5000],
] as const)('区间首次取数按 Retry-After=%s 检查，离开后停止等待', async (retryAfter, firstDelay) => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  vi.useFakeTimers()
  const fetch = vi.fn(async () => preparing(retryAfter))
  vi.stubGlobal('fetch', fetch)
  const controller = new AbortController()
  const result = getLeadershipRange('2026-10-01', '2026-10-15', { signal: controller.signal })
  await vi.advanceTimersByTimeAsync(firstDelay - 1)
  expect(fetch).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(fetch).toHaveBeenCalledTimes(2)
  controller.abort()
  await expect(result).rejects.toMatchObject({ name: 'AbortError' })
  await vi.advanceTimersByTimeAsync(5000)
  expect(fetch).toHaveBeenCalledTimes(2)
})
