import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NInput } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, vi } from 'vitest'
import { h, KeepAlive } from 'vue'
import { createMemoryHistory, createRouter, RouterView, type LocationQueryRaw } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import ReportChart from '@/components/reports/ReportChart.vue'
import { useAppStore } from '@/store/modules/app'
import { weldingRoutes } from '@/router/weldingRoutes'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'

import { queryClient } from '@/api/queryClient'
import type { ReportCreateRequest, ReportJob } from '@/api/generated/types.gen'
import type { WeldingQuery } from '@/types/welding'
import type { ExportFormat } from '@/types/api'
import { weldingLine } from '../../fixtures/type-fixtures'

type ReadContext = { lineId: string; refresh: boolean }
type Signal = AbortSignal | null | undefined
type Workpieces = (kind: string, query: WeldingQuery, signal: Signal, context: ReadContext) => unknown
type AnalysisRequest = { report_type: string; query: WeldingQuery; data_version: string; force: boolean }

export const getWeldingWorkpieces = vi.fn<Workpieces>()
export const getWeeklyReport = vi.fn<Workpieces>()
export const getWeldingDailyWait = vi.fn<(lineId: string, day: string, signal: Signal, refresh: boolean) => unknown>()
export const getWeldingMonths = vi.fn<(lineId: string, projectNo: string, deviceNo: string, signal: Signal, refresh: boolean) => unknown>()
export const getWeldingWorkpieceJobs = vi.fn<(lineId: string, query: WeldingQuery, serial: string, page: number, size: number, signal: Signal, snapshot?: string) => unknown>()
export const getLatestWeldingAnalysis = vi.fn<(kind: string, query: WeldingQuery, version: string, signal: Signal, lineId: string) => unknown>()
export const analyzeWelding = vi.fn<(kind: string, query: WeldingQuery, version: string, signal: Signal, lineId: string, force: boolean) => unknown>()
export const createReport = vi.fn<(body: ReportCreateRequest, deviceId: string) => unknown>()
export const getReportStatus = vi.fn<(reportId: string, deviceId: string) => Partial<ReportJob>>()
export const downloadReportPdf = vi.fn<(reportId: string, deviceId: string) => void>()
export const browserDownload = vi.fn()

function readQuery(params: URLSearchParams, numericDevice = true): WeldingQuery {
  const query: WeldingQuery = { start: params.get('start') ?? '', end: params.get('end') ?? '' }
  const project = params.get('project_no')
  const device = params.get('device_no')
  if (project !== null) query.project_no = project
  if (device !== null) query.device_no = numericDevice ? Number(device) : device
  if (params.has('page')) query.page = Number(params.get('page'))
  if (params.has('page_size')) query.page_size = Number(params.get('page_size'))
  if (params.has('sort_by')) query.sort_by = params.get('sort_by') as WeldingQuery['sort_by']
  if (params.has('anomalies_only')) query.anomalies_only = params.get('anomalies_only') === 'true'
  if (params.has('descending')) query.descending = params.get('descending') === 'true'
  return query
}

function jsonResponse(data: unknown) {
  return Response.json({ success: true, data })
}

function requestBody<T>(body?: BodyInit | null): T {
  if (typeof body !== 'string') throw new Error('Expected a JSON request body')
  return JSON.parse(body) as T
}

function installTransport() {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    const params = url.searchParams
    const signal = options?.signal
    const lineId = new Headers(options?.headers).get('X-Production-Line') ?? ''
    const refresh = params.get('refresh') === 'true'
    const path = url.pathname.replace(/^\/api\/v1\//, '')
    if (path.endsWith('/cancel')) return Response.json({})
    if (path === 'welding/workpieces') return jsonResponse(await getWeldingWorkpieces('workpieces', readQuery(params), signal, { lineId, refresh }))
    if (path === 'welding/dashboard') return jsonResponse(await getWeeklyReport('dashboard', readQuery(params, false), signal, { lineId, refresh }))
    if (path === 'welding/statistics/daily-wait') return jsonResponse(await getWeldingDailyWait(lineId, params.get('day') ?? '', signal, refresh))
    if (path === 'welding/statistics/monthly') {
      return jsonResponse(await getWeldingMonths(lineId, params.get('project_no') ?? '', params.get('device_no') ?? '', signal, refresh))
    }
    if (path === 'welding/workpieces/jobs') {
      const snapshot = params.get('snapshot_version') ?? undefined
      const page = Number(params.get(snapshot ? 'detail_page' : 'page'))
      const size = Number(params.get(snapshot ? 'detail_page_size' : 'page_size'))
      return jsonResponse(await getWeldingWorkpieceJobs(lineId, readQuery(params), params.get(snapshot ? 'workpiece_serial' : 'serial_number') ?? '', page, size, signal, snapshot))
    }
    if (path === 'welding/analysis/latest') {
      return jsonResponse(await getLatestWeldingAnalysis(params.get('report_type') ?? '', readQuery(params), params.get('data_version') ?? '', signal, lineId))
    }
    if (path === 'welding/analysis' && options?.method === 'POST') {
      const payload = requestBody<AnalysisRequest>(options.body)
      return jsonResponse(await analyzeWelding(payload.report_type, payload.query, payload.data_version, signal, lineId, payload.force))
    }
    if (path === 'reports' && options?.method === 'POST') return jsonResponse(await createReport(requestBody<ReportCreateRequest>(options.body), lineId))
    const [resource, reportId, action] = path.split('/')
    if (resource === 'reports' && action === 'status') return jsonResponse(getReportStatus(reportId, lineId))
    if (resource === 'reports' && action === 'download' && params.get('format') === 'html') {
      return new Response('<html>report</html>', { headers: {
        'Content-Type': 'text/html; charset=utf-8', 'Content-Disposition': 'attachment; filename="welding-job.html"',
      } })
    }
    if (resource === 'reports' && action === 'download' && params.get('format') === 'pdf') {
      downloadReportPdf(reportId, lineId)
      return new Response('%PDF-1.7', { headers: { 'Content-Type': 'application/pdf' } })
    }
    throw new Error(`Unexpected welding request ${url.pathname}`)
  })
}

export const dates = { start: '2026-09-01', end: '2026-09-02' }
export const job = (query: WeldingQuery, label = '当前明细', changes: Record<string, unknown> = {}) => ({
  id: 1, start_time: `${query.start} 08:18:00`, end_time: `${query.start} 08:30:00`, serial_number: 'SERIAL-1',
  project_no: 'P01', project_name: label, project_status: 'linked', device_no: 0, robot_no: 2, weld_type_label: '立焊',
  weld_length_m: 18, working_hours: 0.2, job_count: 1, state_label: '待确认（1）', quality_reasons: [], ...changes,
})
export const data = (query: WeldingQuery, label = '当前明细', options: Record<string, unknown> = {}) => ({
  query, data_version: label, summary: { job_count: 3, involved_part_count: 2 }, total: 25, items: [job(query, label)],
  daily: [], device_distribution: [], speed_distribution: [],
  meta: { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2] }, ...options,
})
export const pendingData = (query: WeldingQuery, label: string) => data(query, label, {
  meta: { quality: {}, notices: [], pending_metrics: {}, devices: [0, 1, 2], report_data: { refreshing: true, stale: true, data_as_of: '2026-09-02' } },
})
enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  queryClient.clear()
  installTransport()
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = () => 'blob:report'
    static revokeObjectURL = () => {}
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { browserDownload(this.download) })
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query))
  getWeeklyReport.mockImplementation(async (_kind, query) => data(query, '近一周', {
    summary: { weld_length_m: 0, involved_part_count: 0 },
  }))
  getLatestWeldingAnalysis.mockResolvedValue(null)
  getWeldingDailyWait.mockResolvedValue({ rows: [] })
  getWeldingMonths.mockResolvedValue({ rows: [], totals: { weld_length_m: 0, working_hours: 0, involved_part_count: 0, job_count: 0 } })
  getWeldingWorkpieceJobs.mockImplementation(async (_line, query) => ({ items: [job(query)], total: 1 }))
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
  resetDeviceContext()
})

export async function open(query: LocationQueryRaw = dates, enabled = true) {
  if (!vi.isFakeTimers()) vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-10-26T04:00:00Z'))
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  stubTableLayout()
  setDeviceCatalog({ default_device_id: 'weld-a', items: [{ ...weldingLine('weld-a'), enabled }, weldingLine('weld-b')] })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin', children: [weldingRoutes] },
    { path: '/admin/settings/database', name: 'database', component: { render: () => h('h1', '数据库设置') } },
  ] })
  await router.push({ name: 'welding-report', query })
  const pinia = createPinia()
  useAppStore(pinia).reducedMotion = true
  const wrapper = mount({ render: () => h(RouterView, {}, {
    default: ({ Component }: { Component: import('vue').VNode }) => h(KeepAlive, {}, { default: () => Component }),
  }) }, { attachTo: document.body,
    global: { plugins: [router, pinia], components: { AppDatePicker, AppSelect, NButton, NInput },
      stubs: { teleport: true, ReportChart: true } },
  })
  await flushPromises()
  const button = (label: string) => wrapper.findAll<HTMLButtonElement>('button').find(element => element.text() === label)
  const click = async (label: string) => {
    const target = button(label)
    if (!target) throw new Error(`Missing button ${label}`)
    await target.trigger('click')
    await flushPromises()
  }
  return {
    wrapper, router, button, click,
    async submit() {
      await wrapper.get('form[aria-label="焊接报表查询"]').trigger('submit')
      await flushPromises()
    },
    async select(label: string, value: string | number) {
      const control = wrapper.findAllComponents({ name: 'AppSelect' }).find(component => component.find(`[aria-label="${label}"]`).exists())
      if (!control) throw new Error(`Missing selector ${label}`)
      control.vm.$emit('update:modelValue', value)
      await flushPromises()
    },
    async export(format: ExportFormat) {
      const select = wrapper.getComponent(ReportExportMenu).getComponent({ name: 'AppSelect' })
      select.vm.$emit('change', { target: { value: format }, value: format })
      await flushPromises()
    },
  }
}


export function weldingAnalysis(overview: string) {
  return { overview, status: 'success', mode: 'model', data_version: '当前明细', generated_at: '2026-09-02T10:00:00+08:00',
    features: '长度分布', risks: '核查等待时长', suggestions: '补录来源数据', facts: [] }
}
