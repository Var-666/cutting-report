// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import { setDeviceCatalog } from '@/state/deviceContext'
import { resetAppState } from '../../fixtures/appState'
import { deferred } from '../../fixtures/requests'

enableAutoUnmount(afterEach)
beforeEach(() => setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
  id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
  enabled: true, capabilities: [], home_path: '/admin/cutting/home',
}] }))
afterEach(() => {
  resetAppState()
  vi.restoreAllMocks()
})

const props = { reportType: 'equipment', reportDate: '2026-10-01', dataVersion: 'tasks', summaryDataVersion: 'energy', ready: true } as const

test('切换报表日期会取消旧分析，迟到的结果不能覆盖新日期', async () => {
  const first = deferred<Response>()
  const requests: { signal?: AbortSignal | null; body: unknown }[] = []
  const result = (overview: string) => Response.json({
    success: true, data: { status: 'success', mode: 'model', data_version: 'tasks.energy', overview, facts: [] },
  })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel')) return Response.json({ success: true })
    if (url.pathname !== '/api/v1/analysis') throw new Error(url.pathname)
    requests.push({ signal: init?.signal, body: JSON.parse(String(init?.body)) })
    return requests.length === 1 ? first.promise : result('次日生产记录')
  })
  const view = mount(AnalysisPanel, { props })
  await flushPromises()
  await view.setProps({ reportDate: '2026-10-02' })
  await flushPromises()
  expect(requests[0].signal?.aborted).toBe(true)
  expect(requests[1].body).toMatchObject({ report_date: '2026-10-02', data_version: 'tasks.energy', force: false })
  first.resolve(result('首日生产记录'))
  await flushPromises()
  expect(view.get('#analysis-conclusion-title').text()).toBe('次日生产记录')
  await view.get('button.analysis-reload').trigger('click')
  await flushPromises()
  expect(requests[2].body).toMatchObject({ report_date: '2026-10-02', force: true })
})

test('同一数据版本多次冲突只触发一次原报表同步', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({ detail: '版本已变化' }, { status: 409 }))
  const view = mount(AnalysisPanel, { props })
  await flushPromises()
  expect(view.emitted('refresh-report')).toHaveLength(1)
  await view.setProps({ ready: false })
  await view.setProps({ ready: true })
  await flushPromises()
  expect(view.emitted('refresh-report')).toHaveLength(1)
  await view.setProps({ dataVersion: 'new' })
  await flushPromises()
  expect(view.emitted('refresh-report')).toHaveLength(2)
})
