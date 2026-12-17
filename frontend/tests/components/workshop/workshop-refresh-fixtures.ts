import assert from 'node:assert/strict'
import { flushPromises, mount } from '@vue/test-utils'
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import { NDialogProvider } from 'naive-ui'
import { afterEach, vi } from 'vitest'
import { KeepAlive, h } from 'vue'
import type { VNode } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import type { LocationQueryRaw } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import { reportCache } from '@/api/reportCache'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import { setupSoybeanComponents } from '@/vendor/soybean-admin/components'
import WorkshopView from '@/views/WorkshopView.vue'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'
import { cuttingLine } from '../../fixtures/type-fixtures'

afterEach(() => {
  vi.useRealTimers()
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
  reportCache.clear()
  resetDeviceContext()
})

export const stamp = '2026-09-30'
export const response = (data: unknown) => Response.json({ success: true, data })
export const report = { report_date: stamp, period_start: stamp, period_end: stamp, item_count: 1, confirmed_count: 0 }
export const linked = { start: stamp, end: stamp, task_line: 'Cutter01', task: 'task-8', project: '已查询工程', confirmation: 'confirmed', page: '2' }
export const taskResult = (program_no: string, page = 1) => ({
  report, items: [{ task_id: 'task-8', program_no, project_code: '已查询工程', production_date: stamp }],
  total: 12, page, page_size: 10, project_names: ['已查询工程', '未查询工程'], confirmed_count: 0,
  worker_summaries: [], analysis_source_version: 'workshop-version',
})

export interface WorkshopRequest {
  path: string
  query: URLSearchParams
  method: string
  signal?: AbortSignal | null
  body: Record<string, unknown>
}

export async function open(mode: 'worker' | 'manager', fetchResponse: (call: WorkshopRequest) => Response | Promise<Response>,
  query: LocationQueryRaw = mode === 'worker' ? {} : linked) {
  vi.setSystemTime(new Date(`${stamp}T01:00:00Z`))
  stubTableLayout()
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] })
  const calls: WorkshopRequest[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel') || url.pathname === '/api/v1/operations/browser') return Response.json({})
    const call: WorkshopRequest = { path: url.pathname, query: url.searchParams, method: init?.method ?? 'GET', signal: init?.signal,
      body: init?.body ? JSON.parse(String(init.body)) : {} }
    calls.push(call)
    return fetchResponse(call)
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/workshop', name: 'workshop-report', component: WorkshopView,
      props: { mode, user: { user_id: 'workshop-user', display_name: '当前工人', role: mode === 'worker' ? 'worker' : 'admin' } } },
    { path: '/other', component: { render: () => h('p', '其他页面') } },
  ] })
  await router.push({ path: '/workshop', query })
  const wrapper = mount({ render: () => h(NDialogProvider, {}, { default: () => h(RouterView, {}, {
    default: ({ Component }: { Component?: VNode }) => h(KeepAlive, {}, { default: () => Component }),
  }) }) }, {
    global: { plugins: [router, { install: setupSoybeanComponents }], components: { AppSelect, AppDatePicker },
      stubs: { AnalysisPanel: true, WorkshopStructureCharts: true, teleport: true } },
  })
  await flushPromises()
  return { wrapper, calls, router }
}

export function getButton(root: VueWrapper | Omit<DOMWrapper<Element>, 'exists'>, label: string, selector = 'button') {
  const button = root.findAll<HTMLButtonElement>(selector).find(button => button.text() === label)
  assert.ok(button, label)
  return button
}

export async function openExport(wrapper: VueWrapper) {
  await getButton(wrapper, '导出报表', 'button[aria-haspopup="dialog"]').trigger('click')
  return wrapper.get('[aria-label="导出车间报表"]')
}
