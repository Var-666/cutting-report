// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { toast } from 'vue-sonner'
import AlarmCenterView from '@/views/AlarmCenterView.vue'
import { resetAppState } from '../../fixtures/appState'
import { deferred } from '../../fixtures/requests'

enableAutoUnmount(afterEach)
afterEach(() => {
  resetAppState()
  vi.restoreAllMocks()
})

test('第二页切到当前异常时回到第一页，等待结果期间清除旧告警', async () => {
  const pending = deferred<Response>()
  const queries: URLSearchParams[] = []
  const result = (page: number, open: boolean) => Response.json({ success: true, data: {
    monitors: [],
    incidents: {
      items: [{ incident_id: 'a', machine_no: 'Cutter01', severity: 'high', alarm_code: 'W-104',
        first_start_time: '2026-12-22T09:42:00', closed_duration_seconds: open ? null : 1320,
        alarm_desc: open ? '水压过低' : '气压已恢复', status: open ? 'open' : 'closed' }],
      page, page_count: open ? 1 : 2, total: open ? 1 : 11, all_total: 11, open_count: 1,
      severity_counts: { high: 11 },
    },
    reports: { items: [], page: 1, total: 0, page_count: 1, completed_count: 0 },
  } })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    if (url.pathname !== '/api/v1/alarm-center') throw new Error(url.pathname)
    queries.push(url.searchParams)
    return url.searchParams.has('status') ? pending.promise : result(Number(url.searchParams.get('incident_page')), false)
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  await view.get('.alarm-list button[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(queries.at(-1)?.get('incident_page')).toBe('2')
  expect(view.get('.alarm-name').text()).toBe('气压已恢复')
  const closed = view.get('.alarm-list li button')
  for (const value of ['W-104', '20KW切割机', '12-22 09:42', '已恢复', '22 分钟']) {
    expect(closed.text()).toContain(value)
  }
  const filter = view.get('.alarm-status-filter')
  expect(filter.attributes('aria-pressed')).toBe('false')
  await filter.trigger('click')
  await flushPromises()
  expect(filter.attributes('aria-pressed')).toBe('true')
  expect(filter.attributes('disabled')).toBeDefined()
  expect(view.find('.alarm-name').exists()).toBe(false)
  expect(Object.fromEntries(queries.at(-1)!)).toMatchObject({ incident_page: '1', status: 'open' })
  pending.resolve(result(1, true))
  await flushPromises()
  expect(filter.attributes('disabled')).toBeUndefined()
  expect(view.get('.alarm-name').text()).toBe('水压过低')
  const open = view.get('.alarm-list li button')
  expect(open.text()).toContain('一般')
  expect(open.text()).not.toContain('已恢复')
  const reports = view.findAll('[role="tab"]')[1]
  await reports.trigger('keydown', { key: 'Enter' })
  expect(reports.attributes('aria-selected')).toBe('true')
  await view.get('button[data-slot="duration-bar"]').trigger('click')
  expect(reports.attributes('aria-selected')).toBe('false')
  expect(view.get('.alarm-list button[aria-current="true"]').text()).toContain('水压过低')
  const restoredFilter = view.get('.alarm-status-filter')
  expect(restoredFilter.attributes('aria-pressed')).toBe('true')
  await restoredFilter.trigger('click')
  await flushPromises()
  expect(restoredFilter.attributes('aria-pressed')).toBe('false')
  expect(queries.at(-1)?.has('status')).toBe(false)
  expect(view.get('.alarm-name').text()).toBe('气压已恢复')
})

test('读取失败可从时长面板重试，部分设备读取失败时保留盲区提示，全部恢复后才显示平稳', async () => {
  let result: 'error' | 'partial' | 'ok' = 'error'
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    if (url.pathname !== '/api/v1/alarm-center') throw new Error(url.pathname)
    if (result === 'error') return Response.json({ detail: '读取超时' }, { status: 503 })
    const status = { enabled: true, worker_running: true, last_alarm_id: 0 }
    return Response.json({ success: true, data: {
      monitors: [
        { device_id: 'Cutter01', name: '20KW切割机', status: result === 'partial' ? null : status },
        { device_id: 'Cutter02', name: '30KW切割机', status },
      ],
      incidents: { items: [], page: 1, page_count: 1, total: 0, all_total: 0, open_count: 0, severity_counts: {} },
      reports: { items: [], page: 1, page_count: 1, total: 0, completed_count: 0 },
    } })
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  const ruler = view.get('.ruler-card')
  expect(ruler.text()).toContain('当前告警状态未知')
  expect(view.get('.alarm-list').text()).toContain('告警事件读取失败')
  result = 'partial'
  await ruler.get('button').trigger('click')
  await flushPromises()
  expect(view.get('[role="alert"]').text()).toContain('20KW切割机 监控读取失败')
  expect(ruler.text()).toContain('当前告警不含上述设备')
  expect(ruler.text()).not.toContain('所有设备运行平稳')
  result = 'ok'
  await view.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(view.find('[role="alert"]').exists()).toBe(false)
  expect(ruler.text()).toContain('所有设备运行平稳')
  result = 'error'
  await view.get('button[aria-label="刷新数据"]').trigger('click')
  await flushPromises()
  expect(view.get('[role="alert"]').text()).toContain('当前显示上次成功读取的数据')
  expect(ruler.text()).not.toContain('所有设备运行平稳')
})

test('未启用的监控只弹出短时通知，刷新相同设备不重复提醒', async () => {
  const warning = vi.spyOn(toast, 'warning')
  let enabled = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    if (url.pathname !== '/api/v1/alarm-center') throw new Error(url.pathname)
    return Response.json({ success: true, data: {
      monitors: [{ device_id: 'Cutter01', name: '20KW切割机', status: { enabled, worker_running: enabled, last_alarm_id: 0 } }],
      incidents: { items: [], page: 1, page_count: 1, total: 0, all_total: 0, open_count: 0, severity_counts: {} },
      reports: { items: [], page: 1, page_count: 1, total: 0, completed_count: 0 },
    } })
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  expect(warning).toHaveBeenCalledWith(expect.stringContaining('20KW切割机 监控未启用'), { duration: 4000 })
  const refresh = view.get('button[aria-label="刷新数据"]')
  await refresh.trigger('click')
  await flushPromises()
  expect(warning).toHaveBeenCalledTimes(1)
  enabled = true
  await refresh.trigger('click')
  await flushPromises()
  expect(view.get('[aria-label="设备监控状态"]').text()).not.toContain('未启用')
  enabled = false
  await refresh.trigger('click')
  await flushPromises()
  expect(warning).toHaveBeenCalledTimes(2)
})

test('删除报告可取消，失败后可重试，成功后焦点返回报告页签', async () => {
  const report = { report_id: 'r1', device_id: 'Cutter01', machine_no: 'Cutter01', status: 'completed',
    pdf_filename: 'report.pdf', incident_ids: ['i1'], created_at: '2026-12-22T09:42:00', file_size: 1200 }
  const deletes: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (init?.method === 'DELETE') {
      deletes.push(url.pathname + '/' + new Headers(init.headers).get('X-Production-Line'))
      return deletes.length === 1 ? Response.json({ detail: '文件占用' }, { status: 409 })
        : Response.json({ success: true, data: true })
    }
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    const items = deletes.length < 2 ? [report] : []
    return Response.json({ success: true, data: {
      monitors: [],
      incidents: { items: [], page: 1, page_count: 1, total: 0, all_total: 0, open_count: 0, severity_counts: {} },
      reports: { items, page: 1, total: items.length, page_count: 1, completed_count: items.length },
    } })
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  const tab = view.findAll('[role="tab"]')[1]
  await tab.trigger('keydown', { key: 'Enter' })
  async function confirm(action: string) {
    await view.get('button[aria-label="删除报告 report.pdf"]').trigger('click')
    await flushPromises()
    const buttons = document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button')
    Array.from(buttons).find(button => button.textContent?.trim() === action)!.click()
    await flushPromises()
  }
  await confirm('取消')
  expect(deletes).toHaveLength(0)
  await confirm('删除报告')
  expect(deletes).toEqual(['/api/v1/alarms/reports/r1/Cutter01'])
  expect(view.get('[role="alert"]').text()).toContain('文件占用')
  await confirm('删除报告')
  expect(deletes).toHaveLength(2)
  expect(view.find('button[aria-label="删除报告 report.pdf"]').exists()).toBe(false)
  expect(document.activeElement).toBe(tab.element)
})

test('分析默认展示前两项，展开查看全部发现和建议，报告变化后恢复收起', async () => {
  let id = 'report-1'
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/configuration/alarm-reports') return Response.json({ success: true, data: { enabled: true } })
    if (url.pathname !== '/api/v1/alarm-center') throw new Error(url.pathname)
    return Response.json({ success: true, data: {
      monitors: [],
      incidents: { items: [], page: 1, page_count: 1, total: 0, all_total: 0, open_count: 0, severity_counts: {} },
      reports: { items: [], page: 1, total: 0, page_count: 1, completed_count: 0 },
      latest_model_report: {
        report_id: id, incident_ids: [], machine_no: 'Cutter01', created_at: '2026-12-22T09:42:00',
        analysis: { summary: '告警集中出现', actions: [{ priority: 1, action: '检查冷却系统' }],
          findings: ['压力', '温度', '流量'].map(title => ({ title, severity: 'high', confidence: 0.73, analysis: '现场复查' })) },
      },
    } })
  })
  const view = mount(AlarmCenterView, { attachTo: document.body })
  await flushPromises()
  const panel = view.get('[aria-labelledby="alarm-insights-title"]')
  const toggle = () => panel.get('button[data-slot="toggle-ai"]')
  expect(panel.text()).toContain('压力')
  expect(panel.text()).toContain('温度')
  expect(panel.text()).not.toContain('流量')
  expect(panel.text()).not.toContain('检查冷却系统')
  await toggle().trigger('click')
  await flushPromises()
  expect(panel.text()).toContain('流量')
  expect(panel.text()).toContain('检查冷却系统')
  expect(panel.text()).toContain('73%')
  await toggle().trigger('click')
  await flushPromises()
  expect(panel.text()).not.toContain('流量')
  await toggle().trigger('click')
  id = 'report-2'
  await view.get('button[aria-label="刷新数据"]').trigger('click')
  await flushPromises()
  expect(toggle().attributes('aria-expanded')).toBe('false')
  expect(panel.text()).not.toContain('检查冷却系统')
})
