// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NCheckbox, NInput, NInputNumber } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import type { WeldingWorkpieceRow } from '@/api/generated/types.gen'
import { reportCache } from '@/api/reportCache'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import WeldingWorkpieceJobsDrawer from '@/components/welding/WeldingWorkpieceJobsDrawer.vue'
import WeldingReportView from '@/views/WeldingReportView.vue'
import { weldingMeta } from '../../fixtures/type-fixtures'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.useRealTimers()
  reportCache.clear()
  resetDeviceContext()
})

const weldLine = {
  id: 'weld-a', name: '焊接A', type: 'welding' as const, enabled: true,
  type_name: '焊接', source_key: 'weld-db', capabilities: [], home_path: '/home',
}

function report(query: URLSearchParams, label: string) {
  const row: WeldingWorkpieceRow = {
    serial_number: 'W-001', end_time: `${query.get('start')} 08:30:00`,
    project_no: 'P1', project_name: label, project_status: 'linked',
    weld_length_m: 18, job_count: 1, working_hours: 0.5,
  }
  return Response.json({ success: true, data: {
    report_type: 'jobs',
    query: { ...Object.fromEntries(query), page: Number(query.get('page') ?? 1), page_size: 10, descending: query.get('descending') !== 'false' },
    total: 35,
    items: [row],
    daily: [],
    summary: { job_count: 1, involved_part_count: 1 },
    data_version: label,
    workpiece_snapshot_version: 'a'.repeat(64),
    meta: weldingMeta(),
  } })
}

type ReportReply = (query: URLSearchParams) => Response | Promise<Response>

async function setup(initial?: ReportReply, detail?: ReportReply) {
  setDeviceCatalog({ default_device_id: 'weld-a', items: [weldLine] })
  stubTableLayout()
  const calls: Array<{ query: URLSearchParams; scope: string | null; signal: AbortSignal | null | undefined }> = []
  let respond = initial ?? (query => report(query, `初始作业-${query.get('page') ?? 1}`))
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.includes('/cancel')) return Response.json({})
    if (url.pathname.endsWith('/analysis/latest')) return Response.json({ success: true, data: null })
    if (url.pathname === '/api/v1/welding/workpieces/jobs' && detail) return detail(url.searchParams)
    if (url.pathname !== '/api/v1/welding/workpieces') throw new Error(`Unexpected request ${url.pathname}`)
    calls.push({ query: url.searchParams, scope: new Headers(init?.headers).get('X-Production-Line'), signal: init?.signal })
    return respond(url.searchParams)
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/report', name: 'welding-report', component: WeldingReportView },
      { path: '/report/history', name: 'welding-report-history', component: { render: () => null } },
    ],
  })
  await router.push('/report?start=2026-09-01&end=2026-09-02&sort_by=length&descending=false')
  const wrapper = mount(WeldingReportView, {
    attachTo: document.body,
    global: {
      plugins: [createPinia(), router],
      components: { AppSelect, AppDatePicker, NButton, NCheckbox, NInput, NInputNumber },
      stubs: { teleport: true, WeldingProductionCharts: true, WeldingMonthlyTable: true },
    },
  })
  await flushPromises()
  return { calls, router, wrapper, replyWith: (callback: typeof respond) => { respond = callback } }
}

test('copied dates and sorting determine results and pagination uses the applied query', async () => {
  const { wrapper, calls, router, replyWith } = await setup()
  expect(calls).toHaveLength(1)
  expect(calls[0].query.get('start')).toBe('2026-09-01')
  expect(calls[0].query.get('end')).toBe('2026-09-02')
  expect(calls[0].query.get('sort_by')).toBe('length')
  expect(calls[0].query.get('descending')).toBe('false')
  expect(calls[0].scope).toBe('weld-a')
  expect(wrapper.text()).toContain('初始作业-1')
  const form = wrapper.get('form[aria-label="焊接报表查询"]')
  await form.get('input[placeholder="全部项目"]').setValue('P2')
  expect(calls).toHaveLength(1)
  await form.trigger('submit')
  await flushPromises()
  expect(calls[1].query.get('project_no')).toBe('P2')
  expect(router.currentRoute.value.query.project_no).toBe('P2')
  await wrapper.get('button[aria-label="第 3 页"]').trigger('click')
  await flushPromises()
  expect(calls[2].query.get('project_no')).toBe('P2')
  expect(calls[2].query.get('page')).toBe('3')
  expect(calls[2].query.get('page_size')).toBe('10')
  expect(wrapper.get('button[aria-current="page"]').attributes('aria-label')).toBe('第 3 页')
  expect(wrapper.text()).toContain('初始作业-3')
  replyWith(() => Response.json({ detail: '焊接查询失败' }, { status: 502 }))
  await wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('焊接查询失败')
  expect(wrapper.text()).toContain('初始作业-3')
  expect(router.currentRoute.value.query.page).toBe('3')
})

test('the drawer keeps the workpiece snapshot when detail pages change', async () => {
  const detail = vi.fn((query: URLSearchParams) => {
    if (query.get('detail_page') === '2') {
      return Response.json({ detail: '工件报表已更新' }, {
        status: 409, headers: { 'X-Report-Error': 'workpiece_snapshot_changed' },
      })
    }
    return Response.json({ success: true, data: {
      items: [{ id: 1, serial_number: '缓存作业-001' }], total: 11,
      report_data: { data_as_of: '2026-09-02T10:00:00+08:00', refresh_failed: true },
    } })
  })
  const { wrapper, calls } = await setup(undefined, detail)
  await wrapper.get('button[aria-label="第 3 页"]').trigger('click')
  await flushPromises()
  await wrapper.get('[title="查看 W-001 的焊接作业"]').trigger('click')
  await flushPromises()
  const drawer = wrapper.getComponent(WeldingWorkpieceJobsDrawer)
  expect(drawer.text()).toContain('数据截至')
  expect(drawer.text()).toContain('刷新失败')
  expect(drawer.text()).toContain('缓存作业-001')
  await drawer.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(detail.mock.calls.map(([params]) => params.get('detail_page'))).toEqual(['1', '2'])
  for (const [params] of detail.mock.calls) {
    expect(params.get('page')).toBe('3')
    expect(params.get('snapshot_version')).toBe('a'.repeat(64))
    expect(params.get('workpiece_serial')).toBe('W-001')
  }
  expect(drawer.text()).toContain('工件报表已更新')
  expect(drawer.text()).toContain('缓存作业-001')
  await drawer.findAll('button').find(button => button.text() === '刷新报表')?.trigger('click')
  await flushPromises()
  expect(wrapper.findComponent(WeldingWorkpieceJobsDrawer).exists()).toBe(false)
  expect(calls.at(-1)?.query.get('page')).toBe('3')
})

test('the drawer keeps the snapshot conflict visible while the report is reading another page', async () => {
  const { wrapper, calls, router, replyWith } = await setup(undefined, () =>
    Response.json({ detail: '工件报表已更新' }, {
      status: 409, headers: { 'X-Report-Error': 'workpiece_snapshot_changed' },
    }))
  await wrapper.get('[title="查看 W-001 的焊接作业"]').trigger('click')
  await flushPromises()
  const drawer = wrapper.getComponent(WeldingWorkpieceJobsDrawer)
  expect(drawer.text()).toContain('工件报表已更新')

  let finishPage: ((value: Response) => void) | undefined
  replyWith(() => new Promise(resolve => { finishPage = resolve }))
  await router.push({ query: { ...router.currentRoute.value.query, page: '2' } })
  await flushPromises()
  expect(drawer.text()).toContain('报表正在读取，请稍候')
  expect(drawer.findAll('button').some(button => button.text() === '刷新报表')).toBe(false)
  expect(calls).toHaveLength(2)

  if (!finishPage) throw new Error('Page request was not held')
  replyWith(query => report(query, '已重新读取'))
  finishPage(report(calls[1].query, '第 2 页'))
  await flushPromises()
  const refresh = drawer.findAll('button').find(button => button.text() === '刷新报表')
  if (!refresh) throw new Error('The refresh action should be available again')
  await refresh.trigger('click')
  await flushPromises()
  expect(wrapper.findComponent(WeldingWorkpieceJobsDrawer).exists()).toBe(false)
  expect(calls).toHaveLength(3)
  expect(calls[2].query.get('page')).toBe('2')
  expect(wrapper.text()).toContain('已重新读取')
})

test('a cancelled older result cannot replace the range selected by the latest route', async () => {
  const { wrapper, calls, router, replyWith } = await setup()
  let resolveOld: ((value: Response) => void) | undefined
  replyWith(query => query.get('start') === '2026-09-03'
    ? new Promise(resolve => { resolveOld = resolve })
    : report(query, '最新作业'))
  await router.push('/report?start=2026-09-03&end=2026-09-04')
  await flushPromises()
  const old = calls.at(-1)
  expect(old?.query.get('start')).toBe('2026-09-03')
  expect(wrapper.get('form[aria-label="焊接报表查询"]').attributes('aria-busy')).toBe('true')
  await router.push('/report?start=2026-09-05&end=2026-09-06')
  await flushPromises()
  expect(old?.signal?.aborted).toBe(true)
  expect(wrapper.text()).toContain('最新作业')
  if (!resolveOld || !old) throw new Error('Old request was not held')
  resolveOld(report(old.query, '过期作业'))
  await flushPromises()
  expect(wrapper.text()).not.toContain('过期作业')
  expect(wrapper.text()).toContain('最新作业')
  expect(router.currentRoute.value.query.start).toBe('2026-09-05')
})

test('returning to previously applied filters uses the cached rows without requesting a refresh', async () => {
  const { wrapper, calls } = await setup()
  const form = wrapper.get('form[aria-label="焊接报表查询"]')
  const project = form.get('input[placeholder="全部项目"]')
  await project.setValue('P2')
  await form.trigger('submit')
  await flushPromises()
  expect(calls[1].query.get('project_no')).toBe('P2')
  expect(calls[1].query.has('refresh')).toBe(false)
  await project.setValue('')
  await form.trigger('submit')
  await flushPromises()
  expect(calls).toHaveLength(2)
  expect(wrapper.get('.welding-results-summary').text()).toContain('全部项目')
})

test('a cold snapshot loads silently and displays the result once ready', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  let reads = 0
  const { wrapper, calls } = await setup(query => ++reads === 1
    ? Response.json({ detail: '统计正在生成' }, { status: 503, headers: { 'X-Welding-Error': 'snapshot_refresh_busy' } })
    : report(query, '已准备好'))
  expect(calls).toHaveLength(1)
  expect(wrapper.find('.report-panel-state--loading').exists()).toBe(true)
  expect(wrapper.text()).not.toContain('后台正在准备焊接报表')
  await vi.advanceTimersByTimeAsync(5000)
  await flushPromises()
  expect(calls).toHaveLength(2)
  expect(calls[1].query.has('refresh')).toBe(false)
  expect(wrapper.text()).toContain('已准备好')
  expect(wrapper.text()).not.toContain('后台正在准备焊接报表')
})

test('manual refresh keeps the previous workpieces through a busy response and only refreshes once', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const { wrapper, calls, replyWith } = await setup()
  replyWith(query => query.has('refresh')
    ? Response.json({ detail: '统计正在生成' }, { status: 503, headers: { 'X-Report-Error': 'snapshot_refresh_busy' } })
    : report(query, 'W-NEW'))
  await wrapper.get('form[aria-label="焊接报表查询"]').trigger('submit')
  await flushPromises()
  expect(calls[1].query.get('refresh')).toBe('true')
  expect(wrapper.get('.welding-results tbody').text()).toContain('初始作业-1')
  expect(wrapper.text()).not.toContain('后台正在准备焊接报表')
  await vi.advanceTimersByTimeAsync(5000)
  await flushPromises()
  expect(calls).toHaveLength(3)
  expect(calls[2].query.has('refresh')).toBe(false)
  expect(wrapper.get('.welding-results tbody').text()).toContain('W-NEW')
})

test('leaving a queued source read aborts the network without replay', async () => {
  let finish: ((reply: Response) => void) | undefined
  const { wrapper, calls } = await setup(() => new Promise(resolve => { finish = resolve }))
  expect(wrapper.text()).toContain('正在读取焊接数据')
  expect(calls).toHaveLength(1)
  wrapper.unmount()
  expect(calls[0].signal?.aborted).toBe(true)
  finish?.(report(calls[0].query, '迟到结果'))
  await flushPromises()
  expect(calls).toHaveLength(1)
})
