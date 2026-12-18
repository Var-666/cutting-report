// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NRadioButton, NRadioGroup } from 'naive-ui'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import AlarmCenterView from '@/views/AlarmCenterView.vue'
import { cuttingLine, deferred, weldingLine } from '../../fixtures/type-fixtures'

const status = { enabled: true, worker_running: true, machine_nos: ['Cutter01'] }
const reportConfig = '/api/v1/configuration/alarm-reports'
const endpoint = '/api/v1/alarms'
const json = (data: unknown) => Response.json({ success: true, data })
const incidentPage = (items: unknown[]) => ({ items, page: 1, page_size: 15, total: items.length,
  all_total: items.length, open_count: items.length, page_count: 1, severity_counts: {}, dominant_alarm: null })
const reportPage = (items: unknown[]) => ({ items, page: 1, page_size: 10, total: items.length, completed_count: 0, page_count: 1 })

enableAutoUnmount(afterEach)
beforeEach(() => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
})
afterEach(resetDeviceContext)

function alarmResponses({ incidents = [], recent = [], reports = [], config = () => json({ enabled: true }), readStatus = () => json(status) }: {
  incidents?: unknown[]; recent?: unknown[]; reports?: unknown[];
  config?: (init?: RequestInit) => Response | Promise<Response>;
  readStatus?: (signal?: AbortSignal | null) => Response | Promise<Response>;
} = {}) {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const { pathname } = new URL(String(input), 'http://localhost')
    if (pathname === reportConfig) return config(init)
    if (pathname === `${endpoint}/status`) return readStatus(init?.signal)
    if (pathname === `${endpoint}/incidents/page`) return json(incidentPage(incidents))
    if (pathname === `${endpoint}/reports`) return json(recent)
    if (pathname === `${endpoint}/reports/page`) return json(reportPage(reports))
    if (pathname.endsWith('/cancel') && init?.method === 'POST') return json({})
    throw new Error(`Unexpected request: ${pathname}`)
  })
}

function openAlarmCenter(attachTo?: HTMLElement) {
  return mount(AlarmCenterView, { attachTo, global: { stubs: { teleport: true }, components: { NButton, NRadioButton, NRadioGroup } } })
}

test('completed alarms hide evidence references and retain PDF actions while failed reports have no file link', async () => {
  const incident = { incident_id: 'incident', machine_no: 'Cutter01', severity: 'warning', status: 'open', alarm_desc: '水冷机报警', pdf_report_id: 'report', report_status: 'completed', report_view_url: '/api/reports/Cutter01/view' }
  const report = {
    report_id: 'report', machine_no: 'Cutter01', incident_ids: ['incident'], status: 'completed', model_status: 'model',
    pdf_filename: 'Cutter01_智能告警报告_20261007.pdf',
    download_url: '/api/reports/Cutter01/download', view_url: '/api/reports/Cutter01/view',
    analysis: {
      overall_risk: 'warning', summary: 'Cutter01出现水冷机报警（依据 [E001]）',
      findings: [{ title: 'Cutter01水冷机报警', analysis: '检查Cutter01冷却系统 [E001]', possible_causes: ['Cutter01冷却异常'], confidence: 0.6, evidence_ids: ['E001'] }],
      actions: [{ action: '检查Cutter01冷却水', evidence_ids: ['E001'] }],
      facts: [{ id: 'E001', machine_no: 'Cutter01', alarm_desc: '水冷机报警' }], limitations: ['Cutter01缺少维修记录'],
    },
  }
  const originalReport = structuredClone(report)
  const failed = { report_id: 'failed', machine_no: 'Cutter01', incident_ids: ['incident'], status: 'failed',
    created_at: '2026-10-08T09:00:00+08:00', error_message: '模型接口限流' }
  alarmResponses({ incidents: [incident], recent: [report], reports: [report, failed] })
  const wrapper = openAlarmCenter()
  await flushPromises()
  const text = wrapper.text()
  expect(text).not.toContain('Cutter01')
  expect(text).toContain('20KW切割机_智能告警报告_20261007.pdf')
  expect(text).toContain('检查20KW切割机冷却系统')
  expect(text).not.toContain('E001')
  expect(wrapper.find('.alarm-ai-panel dl').exists()).toBe(false)
  expect(wrapper.find('.alarm-ai-panel .n-collapse').exists()).toBe(false)
  expect(text).toContain('置信度 60%')
  const table = wrapper.get('[aria-label="实体告警报告"]')
  expect(table.find('a[href="/api/reports/Cutter01/download"]').exists()).toBe(true)
  expect(table.find('a[href="/api/reports/Cutter01/view"]').exists()).toBe(true)
  const failedRow = table.findAll('tbody tr').find(row => row.text().includes('模型接口限流'))
  assert.ok(failedRow)
  expect(failedRow.text()).toContain('20KW切割机_告警报告_20261008')
  expect(failedRow.text()).toContain('生成失败')
  expect(failedRow.find('a').exists()).toBe(false)
  expect(report).toEqual(originalReport)
})

test('incident links follow independent report status even for an older report outside the recent list', async () => {
  const cases = [
    { incident_id: 'old-completed', pdf_report_id: 'old-report', report_status: 'completed', report_view_url: '/api/v1/alarms/reports/old-report/view', label: '查看' },
    { incident_id: 'generating', pdf_report_id: 'generating-report', report_status: 'generating', report_view_url: '/not-ready', label: '生成中' },
    { incident_id: 'failed', pdf_report_id: 'failed-report', report_status: 'failed', report_error_message: '模型服务不可用', label: '生成失败' },
    { incident_id: 'pending', pdf_report_id: null, label: '待生成' },
    { incident_id: 'missing', pdf_report_id: 'missing-report', report_status: null, label: '报告不存在' },
    { incident_id: 'no-file', pdf_report_id: 'no-file-report', report_status: 'completed', report_view_url: null, label: '报告不可用' },
  ]
  const items = cases.map((item) => ({ ...item, machine_no: 'Cutter01', severity: 'warning', status: 'open' }))
  alarmResponses({ incidents: items })
  const wrapper = openAlarmCenter()
  await flushPromises()
  const rows = wrapper.get('[aria-label="切割机告警事件"]').findAll('tbody tr')
  expect(rows).toHaveLength(cases.length)
  for (const [index, item] of cases.entries()) {
    expect(rows[index].text()).toContain(item.label)
    expect(rows[index].text()).toContain('异常')
    expect(rows[index].text()).toContain('待处理')
    expect(rows[index].find('a').exists()).toBe(item.incident_id === 'old-completed')
  }
  expect(rows[0].get('a').attributes('href')).toBe('/api/v1/alarms/reports/old-report/view')
  expect(rows[2].get('[title="模型服务不可用"]').text()).toContain('生成失败')
  expect(wrapper.text()).not.toContain('已归档')
})

test('leaving during initialization aborts the request and installs no later timers', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  try {
    const pending = deferred<Response>()
    const readStatus = vi.fn((_signal?: AbortSignal | null) => pending.promise)
    alarmResponses({ readStatus })
    const wrapper = openAlarmCenter()
    expect(wrapper.findAll('[role="status"]').some(node => node.text().includes('正在读取'))).toBe(true)
    wrapper.unmount()
    expect(readStatus.mock.lastCall?.[0]?.aborted).toBe(true)
    pending.resolve(json(status))
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    vi.useRealTimers()
  }
})

test('shared alarms merge enabled cutters, paginate globally and identify missing data', async () => {
  const ids = ['Cutter01', 'Cutter02', 'Cutter03']
  setDeviceCatalog({ default_device_id: 'Weld', items: [
    ...ids.map(cuttingLine), { ...cuttingLine('Cutter04'), enabled: false }, weldingLine('Weld'),
  ] })
  const reads: string[][] = []
  let offline = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const { pathname, searchParams } = new URL(String(input), 'http://localhost')
    if (pathname === reportConfig) return json({ enabled: true })
    const id = searchParams.get('device_id') || ''
    reads.push([id, new Headers(init?.headers).get('X-Production-Line') || ''])
    if (pathname === `${endpoint}/status`) {
      if (offline && id === 'Cutter02') return Response.json({ success: false, detail: '离线' })
      return json({ ...status, machine_nos: [id] })
    }
    if (pathname === `${endpoint}/incidents/page`) {
      const events = Array.from({ length: 4 }, (_, i) => {
        const n = 12 - 3 * i - ids.indexOf(id)
        return { incident_id: String(n), machine_no: id, severity: 'high', status: i ? 'closed' : 'open',
          first_seen_at: new Date(n * 1000).toISOString(), alarm_desc: `event-${n}` }
      })
      const items = searchParams.get('status') === 'open' ? events.slice(0, 1) : events
      return json({ ...incidentPage(items), open_count: 1, all_total: 4, severity_counts: { high: 4 } })
    }
    if (pathname === `${endpoint}/reports`) return json([])
    if (pathname === `${endpoint}/reports/page`) return json(reportPage([{
      machine_no: id, report_id: id, incident_ids: [], status: 'completed', view_url: `/view?device_id=${id}`,
    }]))
    throw new Error(pathname)
  })
  const wrapper = openAlarmCenter()
  await flushPromises()
  expect(reads).toEqual(ids.flatMap(id => Array.from({ length: 4 }, () => [id, id])))
  expect(wrapper.findAll('.monitor-card')).toHaveLength(3)
  const events = wrapper.get('[aria-label="切割机告警事件"]')
  const labels = () => wrapper.get('[aria-label="切割机告警事件"]').findAll('.alarm-name').map(node => node.text())
  expect(labels()).toEqual(Array.from({ length: 10 }, (_, i) => `event-${12 - i}`))
  expect(wrapper.get('[aria-label="实体告警报告"]').find('a[href="/view?device_id=Cutter03"]').exists()).toBe(true)
  await events.get('button[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(labels()).toEqual(['event-2', 'event-1'])
  await wrapper.get('.alarm-status-filter').trigger('click')
  await flushPromises()
  expect(labels()).toEqual(['event-12', 'event-11', 'event-10'])
  offline = true
  await wrapper.get('.alarm-refresh-button').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('30KW切割机')
  expect(labels()).toEqual(['event-12', 'event-10'])
})

test.each(['incidents', 'reports'])('deep %s page excludes a failed cutter and recalculates both tables', async kind => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: ['Cutter01', 'Cutter02'].map(cuttingLine) })
  let offline = true
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const { pathname, searchParams } = new URL(String(input), 'http://localhost')
    if (pathname === reportConfig) return json({ enabled: true })
    const id = searchParams.get('device_id')
    if (pathname === `${endpoint}/status`) return json({ ...status, machine_nos: [id] })
    if (pathname === `${endpoint}/reports`) return json([])
    const page = Number(searchParams.get('page'))
    const size = Number(searchParams.get('page_size'))
    const total = id === 'Cutter01' ? 101 : 3
    if (offline && id === 'Cutter01' && page === 2 && pathname === `${endpoint}/${kind}/page`) {
      return Response.json({ success: false, detail: 'offline' })
    }
    const items = Array.from({ length: total }, (_, i) => {
      const time = new Date((total - i) * 1000).toISOString()
      return { machine_no: id, incident_id: String(i), first_seen_at: time, alarm_desc: `${id}-event-${i}`,
        report_id: String(i), created_at: time, incident_ids: [], pdf_filename: `${id}-report-${i}` }
    }).slice((page - 1) * size, page * size)
    const pagination = { page, total, page_count: Math.ceil(total / size), page_size: size }
    if (pathname === `${endpoint}/incidents/page`) {
      return json({ ...incidentPage(items), ...pagination, open_count: total, all_total: total, severity_counts: { high: total } })
    }
    if (pathname === `${endpoint}/reports/page`) return json({ ...reportPage(items), ...pagination, completed_count: total })
    throw new Error(pathname)
  })
  const wrapper = openAlarmCenter()
  await flushPromises()
  const table = kind === 'incidents' ? '切割机告警事件' : '实体告警报告'
  await wrapper.get(`[aria-label="${table}"] button[aria-label="第 11 页"]`).trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('20KW切割机')
  expect(wrapper.findAll('.alarm-kpi strong').map(node => node.text())).toEqual(['1', '3', '3', '3'])
  expect(wrapper.findAll('.alarm-name').map(node => node.text())).toEqual([0, 1, 2].map(i => `Cutter02-event-${i}`))
  expect(wrapper.findAll('.report-name').map(node => node.text())).toEqual([0, 1, 2].map(i => `30KW切割机-report-${i}`))
  offline = false
  await wrapper.get('.alarm-refresh-button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.findAll('.alarm-kpi strong').map(node => node.text())).toEqual(['2', '104', '104', '104'])
})


test('report switch waits for the server, preserves the saved value on failure and updates pending events', async () => {
  const pending = deferred<Response>()
  const writes: unknown[] = []
  alarmResponses({
    incidents: [{ incident_id: 'i1', severity: 'warning', status: 'open', pdf_report_id: null }],
    config: init => {
      if (init?.method !== 'PUT') return json({ enabled: true })
      writes.push(JSON.parse(String(init.body)))
      return writes.length === 1 ? pending.promise : Response.json({ success: false, detail: 'offline' })
    },
  })
  const wrapper = openAlarmCenter()
  await flushPromises()
  const toggle = wrapper.get('[role="switch"]')
  expect(toggle.attributes('aria-checked')).toBe('true')
  await toggle.trigger('click')
  await toggle.trigger('click')
  expect(writes).toEqual([{ enabled: false }])
  expect(toggle.attributes('aria-checked')).toBe('true')
  pending.resolve(json({ enabled: false }))
  await flushPromises()
  expect(toggle.attributes('aria-checked')).toBe('false')
  expect(wrapper.get('[aria-label="切割机告警事件"]').text()).toContain('已暂停')
  await toggle.trigger('click')
  await flushPromises()
  expect(writes[1]).toEqual({ enabled: true })
  expect(toggle.attributes('aria-checked')).toBe('false')
  expect(wrapper.get('[role="alert"]').text()).toContain('offline')
})

test('failed configuration reads disable the switch without blocking report history', async () => {
  alarmResponses({ config: () => Response.json({ success: false }), reports: [
    { report_id: 'history', status: 'completed', incident_ids: [], download_url: '/history.pdf' },
  ] })
  const wrapper = openAlarmCenter()
  await flushPromises()
  expect(wrapper.get('[role="switch"]').attributes('tabindex')).not.toBe('0')
  expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  expect(wrapper.find('a[href="/history.pdf"]').exists()).toBe(true)
})

test('delete confirms a completed report on its original cutter, retains failures and refreshes the list', async () => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: ['Cutter01', 'Cutter02'].map(cuttingLine) })
  const deletes: string[][] = []
  let removed = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const { pathname, searchParams } = new URL(String(input), 'http://localhost')
    const id = searchParams.get('device_id') || ''
    if (pathname === reportConfig) return json({ enabled: false })
    if (pathname === `${endpoint}/status`) return json(status)
    if (pathname === `${endpoint}/incidents/page`) return json(incidentPage([]))
    if (pathname === `${endpoint}/reports`) return json([])
    if (pathname === `${endpoint}/reports/page`) return json(reportPage(id === 'Cutter02' && !removed ? [
      { report_id: 'r2', machine_no: id, status: 'completed', incident_ids: [], pdf_filename: 'sample.pdf' },
    ] : []))
    if (init?.method === 'DELETE') {
      deletes.push([pathname, id, new Headers(init.headers).get('X-Production-Line') || ''])
      if (deletes.length === 1) return Response.json({ success: false, detail: 'offline' })
      removed = true
      return json(true)
    }
    throw new Error(pathname)
  })
  const wrapper = openAlarmCenter(document.body)
  await flushPromises()
  const trigger = wrapper.get('button[aria-label="删除报告 sample.pdf"]')
  async function click(label: string) {
    const button = wrapper.findAll('button').find(node => node.text() === label)
    assert.ok(button)
    await button.trigger('click')
    await flushPromises()
  }
  await trigger.trigger('click')
  await flushPromises()
  await click('取消')
  expect(deletes).toHaveLength(0)
  await trigger.trigger('click')
  await flushPromises()
  await click('删除报告')
  expect(deletes).toEqual([[`${endpoint}/reports/r2`, 'Cutter02', 'Cutter02']])
  expect(wrapper.get('[role="alert"]').text()).toContain('offline')
  expect(wrapper.findAll('.report-name')).toHaveLength(1)
  await click('删除报告')
  expect(deletes).toHaveLength(2)
  expect(wrapper.findAll('.report-name')).toHaveLength(0)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

test('alarm summary expands the remaining findings and actions together', async () => {
  alarmResponses({ recent: [{
    report_id: 'more', machine_no: 'Cutter01', status: 'completed', model_status: 'model',
    analysis: { summary: '风险', overall_risk: 'high', facts: [], limitations: [],
      findings: [1, 2, 3, 4].map(id => ({ title: String(id), analysis: '记录', evidence_ids: ['E001'] })),
      actions: [1, 2, 3].map(priority => ({ priority, action: '核对', evidence_ids: ['E001'] })),
    },
  }] })
  const wrapper = openAlarmCenter()
  await flushPromises()
  expect(wrapper.findAll('.alarm-ai-finding')).toHaveLength(3)
  expect(wrapper.findAll('.alarm-ai-actions li')).toHaveLength(2)
  await wrapper.get('.alarm-ai-panel button[aria-expanded="false"]').trigger('click')
  expect(wrapper.findAll('.alarm-ai-finding')).toHaveLength(4)
  expect(wrapper.findAll('.alarm-ai-actions li')).toHaveLength(3)
})
