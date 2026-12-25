// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import AdminHomeView from '@/views/AdminHomeView.vue'
import { resetAppState } from '../../fixtures/appState'
import { setDeviceCatalog } from '@/state/deviceContext'
import { reportCache } from '@/api/reportCache'

vi.mock('echarts/core', () => ({
  use: vi.fn(),
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() })),
  graphic: { LinearGradient: class LinearGradient {} },
}))

enableAutoUnmount(afterEach)
beforeEach(() => {
  resetAppState()
  reportCache.clear()
  setDeviceCatalog({
    default_device_id: 'Cutter01',
    items: [{ id: 'Cutter01', name: '20KW切割机', type: 'cutting', type_name: '切割', enabled: true, source_key: 'cut', capabilities: [], home_path: '/admin/cutting/home' }],
  })
  if (typeof globalThis.ResizeObserver === 'undefined') {
    vi.stubGlobal('ResizeObserver', class {
      observe() {}
      unobserve() {}
      disconnect() {}
    })
  }
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const ok = (data: unknown) => Response.json({ success: true, data })

function mockApis(options: { energyConnected?: boolean; energyFail?: boolean; alarms?: 'disabled' | 'empty' | 'failed' } = {}) {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/leadership-report') {
      return ok({
        month: '2026-12',
        source_mode: 'sqlserver',
        active_day_count: 18,
        snapshot: { data_as_of: '2026-12-22T09:42:00+08:00', stale: false, refreshing: false },
        current_month_total: { task_count: 248, cut_length_m: 12486.5, work_time_seconds: 527040 },
        comparison_metrics: { task_count: 5.2, cut_length_m: 8.4, work_time_seconds: -1.6 },
        daily_records: [
          { period_start: '2026-12-20', task_count: 8, cut_length_m: 412, work_time_seconds: 17280 },
          { period_start: '2026-12-21', task_count: 17, cut_length_m: 866.4, work_time_seconds: 34200 },
          { period_start: '2026-12-22', task_count: 20, cut_length_m: 954.6, work_time_seconds: 38160 },
        ],
      })
    }
    if (url.pathname === '/api/v1/energy-report/month') {
      if (options.energyFail) return Response.json({ success: false, message: '能耗不可用' }, { status: 500 })
      return ok({
        energy_connected: options.energyConnected !== false,
        units: { electricity: 'kWh', gas: 'Nm³' },
        summary: {
          electricity: { value: 3412.8 },
          gas: { value: 628.4 },
        },
      })
    }
    if (url.pathname === '/api/v1/alarms/status') {
      if (options.alarms === 'failed') return Response.json({ detail: '读取超时' }, { status: 503 })
      return ok({ enabled: options.alarms !== 'disabled' })
    }
    if (url.pathname === '/api/v1/alarms/incidents') {
      if (options.alarms) return ok([])
      return ok([
        {
          incident_id: 'inc-1',
          machine_no: 'Cutter01',
          severity: 'high',
          alarm_code: 'W-104',
          alarm_desc: '冷却水压过低',
          alarm_class: '冷却系统',
          status: 'open',
          last_seen_at: '2026-12-22T09:42:00+08:00',
        },
        {
          incident_id: 'inc-2',
          machine_no: 'Cutter01',
          severity: 'medium',
          alarm_code: 'G-202',
          alarm_desc: '气压已恢复',
          alarm_class: '供气系统',
          status: 'closed',
          last_seen_at: '2026-12-22T06:42:00+08:00',
        },
      ])
    }
    return ok({})
  })
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: AdminHomeView },
      { path: '/admin/reports/leadership', component: { template: '<div />' } },
      { path: '/admin/reports/workshop', component: { template: '<div />' } },
      { path: '/admin/alarms', component: { template: '<div />' } },
    ],
  })
  await router.push('/')
  const wrapper = mount(AdminHomeView, {
    attachTo: document.body,
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  return wrapper
}

describe('AdminHomeView', () => {
  test('展示 3:1 生产与能耗概览、活跃日历和最近告警', async () => {
    mockApis()
    const view = await mountView()
    expect(view.text()).toContain('12,486.5')
    expect(view.text()).toContain('248')
    expect(view.text()).toContain('3,412.8')
    expect(view.text()).toContain('628.4')
    expect(view.get('.cut-cal__stat').text()).toContain('18')
    expect(view.get('.cut-open-badge').text()).toContain('1 未解除')
    const alarms = view.findAll('.cut-alarm-row')
    expect(alarms).toHaveLength(2)
    for (const value of ['冷却水压过低', '冷却系统', '未解除', '09:42:00']) expect(alarms[0].text()).toContain(value)
    expect(alarms[1].text()).toContain('已解除')
  })

  test.each([
    ['disabled', '告警监控未启用'],
    ['empty', '当前暂无告警'],
    ['failed', '告警读取失败'],
  ] as const)('最近告警无记录时区分监控状态 %s', async (alarms, message) => {
    mockApis({ alarms })
    const view = await mountView()
    const section = view.get('[aria-labelledby="cut-alarm-title"]')
    expect(section.get('[role="status"]').text()).toBe(message)
    expect(section.find('.cut-open-badge').exists()).toBe(false)
  })

  test('活跃日历聚焦后显示当日任务、切割长度和工时，无记录和未来日期分别处理', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-22T10:00:00+08:00'))
    mockApis()
    const view = await mountView()
    const focusDay = async (day: number) => {
      const target = view.get<HTMLElement>(`[aria-label="12月${day}日"]`)
      target.element.focus()
      await flushPromises()
      return document.querySelector('[role="tooltip"]')?.textContent
    }
    expect(await focusDay(21)).toContain('任务 17 项 · 切割 866.4 米 · 工时 09:30:00')
    expect(await focusDay(19)).toContain('无生产记录')
    expect(view.get('.cut-cal__day.is-future').attributes('tabindex')).toBeUndefined()
  })

  test('能耗未接入时显示单一占位状态', async () => {
    mockApis({ energyConnected: false })
    const view = await mountView()
    expect(view.text()).toContain('能耗数据源暂未接入')
    expect(view.find('.cut-energy-list').exists()).toBe(false)
  })

  test('能耗读取失败时显示失败告警并保留生产数据', async () => {
    mockApis({ energyFail: true })
    const view = await mountView()
    expect(view.text()).toContain('部分概览数据读取失败')
    expect(view.text()).toContain('12,486.5')
    expect(view.find('.cut-energy-state.is-err').text()).toContain('读取失败')
  })
})
