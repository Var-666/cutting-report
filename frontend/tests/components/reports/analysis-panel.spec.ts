// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'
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
  await view.get('[data-slot="analysis-reload"]').trigger('click')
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

test('旧四段分析沿用双栏，版本过期后仍保留原文和生成时间，移除当前报表的指标与趋势', async () => {
  const view = mount(ReportAnalysis, { props: {
    analysis: {
      status: 'success', mode: 'model', cached: true, data_version: 'original',
      generated_at: '2026-12-18T01:02:00Z', facts: [],
      overview: '历史结论。原报告摘要。', features: '产出增加。', alerts: '工时待核对。', suggestions: '核对任务记录。',
    },
    loading: false, ready: true, reportVersion: 'original',
    appliedTotal: { task_count: 37, cut_length_m: 1200, groove_length_m: 0, work_time_seconds: 3600 },
  } })
  expect(view.text()).toContain('依据 37 项任务')
  expect(view.get('.analysis-mode').text()).toContain('09:02')
  expect(view.get('[aria-label="关键衍生指标"]').text()).toContain('0.0')
  await view.setProps({ reportVersion: 'updated' })
  expect(view.get('.analysis-mode').text()).toBe('历史统计')
  expect(view.get('#analysis-conclusion-title').text()).toBe('历史结论')
  expect(view.get('[aria-label="分析摘要"]').text()).toBe('原报告摘要。')
  const findings = view.get('.cb-main-col [aria-label="关键发现"]').text()
  expect(findings).toContain('产出增加。')
  expect(findings).toContain('工时待核对。')
  expect(view.get('aside[aria-label="建议跟进"]').text()).toContain('核对任务记录。')
  expect(view.get('time').text()).toBe('2026年12月18日 09:02:00')
  expect(view.text()).not.toContain('依据 37 项任务')
  expect(view.find('[aria-label="关键衍生指标"]').exists()).toBe(false)
  expect(view.find('.cb-trace-box').exists()).toBe(false)
})
