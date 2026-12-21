import { afterEach, expect, test, vi } from 'vitest'
import { analyzeReport } from '@/api/cutting'
import { deviceSelection, loadDevices, resetDevices } from '@/state/devices'
import { setDeviceCatalog } from '@/state/deviceContext'
import { expireSession } from '@/state/session'
import { resetAppState } from '../../fixtures/appState'
import { deferred } from '../../fixtures/requests'

afterEach(() => {
  resetAppState()
  vi.useRealTimers()
})

const catalog = (id: string) => ({
  default_device_id: id,
  items: [{ id, type: 'cutting' as const, name: id, type_name: '切割', enabled: true,
    source_key: 'test-source', home_path: '/admin/cutting/home', capabilities: [] }],
})

test('空目录是有效的加载结果，再次读取不重复请求', async () => {
  const fetch = vi.fn(async () => Response.json({ success: true, data: { default_device_id: '', items: [] } }))
  vi.stubGlobal('fetch', fetch)
  await loadDevices({ includeLines: true })
  await loadDevices({ includeLines: true })
  expect(deviceSelection).toMatchObject({ id: '', items: [], ready: true, loading: false, error: '' })
  expect(fetch).toHaveBeenCalledOnce()
})

test('重置后立即加载新目录，旧请求结束不能覆盖选择或提前结束新请求', async () => {
  const old = deferred<Response>()
  const current = deferred<Response>()
  const fetch = vi.fn().mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise)
  vi.stubGlobal('fetch', fetch)
  const first = loadDevices()
  resetDevices()
  const next = loadDevices()
  expect(fetch).toHaveBeenCalledTimes(2)
  old.resolve(Response.json({ success: true, data: catalog('Cutter01') }))
  await first
  expect(deviceSelection).toMatchObject({ id: '', items: [], ready: false, loading: true })
  current.resolve(Response.json({ success: true, data: catalog('Cutter02') }))
  await next
  expect(deviceSelection).toMatchObject({ id: 'Cutter02', ready: true, loading: false, error: '' })
})

test('会话过期后即使重新选择相同设备，也不能重试旧会话的分析', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn(async () => Response.json({ detail: '准备中' },
    { status: 503, headers: { 'X-Report-Error': 'snapshot_refresh_busy' } }))
  vi.stubGlobal('fetch', fetch)
  setDeviceCatalog(catalog('Cutter01'))
  const analysis = analyzeReport({ reportType: 'workshop', reportDate: '2026-10-12' })
  await vi.advanceTimersByTimeAsync(100)
  expireSession()
  setDeviceCatalog(catalog('Cutter01'))
  const result = expect(analysis).rejects.toMatchObject({ name: 'AbortError' })
  await vi.advanceTimersByTimeAsync(5000)
  await result
  expect(fetch).toHaveBeenCalledOnce()
})
