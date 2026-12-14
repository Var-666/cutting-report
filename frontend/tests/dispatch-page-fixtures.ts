import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NAutoComplete, NDialogProvider } from 'naive-ui'
import { afterEach, vi } from 'vitest'
import { KeepAlive, h, type VNode } from 'vue'
import { createMemoryHistory, createRouter, RouterView, type LocationQueryRaw } from 'vue-router'
import { reportCache } from '../src/api/reportCache'
import AppSelect from '../src/components/AppSelect.vue'
import { setupSoybeanComponents } from '../src/vendor/soybean-admin/components'
import CuttingDispatchView from '../src/views/CuttingDispatchView.vue'
import { stubTableLayout } from './table-layout-fixture.mjs'

export const response = (data: unknown) => Response.json({ success: true, data })
export const ready = {
  can_push: true, pdm: { label: 'PDM 正常' }, file_source: { label: '文件服务正常' },
  magic_box: { configured: true, machine_ips: ['10.147.1.40', '10.147.1.38', '10.147.1.85', '10.147.1.41'] },
}
export const projects = [
  { project_id: 'P1', project_name: '扬州切割联调项目', ship_no: 'CMYZ0177' },
  { project_id: 'P2', project_name: '文件派发模拟项目', ship_no: 'CMYZ0188' },
  { project_id: 'P3', project_name: '备用生产项目', ship_no: 'CMYZ0199' },
]
export const catalog = (id: string, title = `目录-${id}`) => ({ catalog_id: id, title, children: [] })
export const file = (id: string, status?: { status: string; status_label: string; stage_label: string }) => ({
  document_id: id, version_id: 'v1', normalized_path: `files/${id}.gen`, document_no: `${id}.gen`,
  file_format: '.gen', path_available: true, operate_time: '2026-09-30T07:30:00+08:00', dispatch_status: status,
})

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  reportCache.invalidate('cutting:')
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
})

export type DispatchRead = {
  path: string
  query: URLSearchParams
  signal?: AbortSignal | null
  method: string
  body?: BodyInit | null
}
type Handler = (call: DispatchRead, attempt: number) => Response | Promise<Response>

export async function open({ handlers = {}, query = {} }: {
  handlers?: Record<string, Handler>
  query?: LocationQueryRaw
} = {}) {
  stubTableLayout()
  vi.stubGlobal('matchMedia', () => Object.assign(new EventTarget(), { matches: false }))
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  const calls: DispatchRead[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel') || url.pathname === '/api/v1/operations/browser') return Response.json({})
    const path = url.pathname.replace(/^\/api\/v1\/cutting\//, '')
    const call = { path, query: url.searchParams, signal: init?.signal, method: init?.method ?? 'GET', body: init?.body }
    calls.push(call)
    const handler = handlers[path]
    if (handler) return handler(call, calls.filter(item => item.path === path).length)
    if (path === 'status') return response(ready)
    if (path === 'projects') return response({ items: projects })
    if (path === 'catalogs') {
      const id = call.query.get('project_id')
      const project = projects.find(item => item.project_id === id)
      if (!project) throw new Error(`Unknown project ${id}`)
      const root = { catalog_id: id, title: project.project_name, children: [catalog(`C-${id}`)] }
      return response({ tree: [root] })
    }
    if (path === 'machines') return response({ items: [
      { machine_ip: '10.147.1.40', online: true }, { machine_ip: '10.147.1.38', online: false },
      { machine_ip: '10.147.1.85', server_name: 'Cutter03', online: true },
      { machine_ip: '10.147.1.41', server_name: '其他机床', online: true },
      { machine_ip: '10.147.1.42', online: true },
    ] })
    if (path === 'files' && call.query.get('keyword') === '不存在') return response({ items: [], page: 1, page_size: 10, total: 0 })
    if (path === 'files') return response({ items: [
      file('Z806C080A001', { status: 'sent', status_label: '已派发', stage_label: '推送完成' }), file('待派发文件'),
    ], page: 1, page_size: 10, total: 2 })
    if (path === 'dispatches') return response({ items: [], total: 0, page: 1, page_size: 10 })
    if (path === 'dispatches/trend') return response({ ...Object.fromEntries(call.query), items: [], machine_ips: [], timezone: 'Asia/Shanghai' })
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  const router = createRouter({
    history: createMemoryHistory(), routes: [
      { path: '/dispatch', name: 'cutting-dispatch', component: CuttingDispatchView },
      { path: '/other', component: { render: () => h('h1', '其他页面') } },
    ],
  })
  await router.push({ path: '/dispatch', query })
  const wrapper = mount({
    render: () => h(NDialogProvider, {}, { default: () => h(RouterView, {}, {
      default: ({ Component }: { Component: VNode }) => h(KeepAlive, {}, { default: () => Component }),
    }) }),
  }, { attachTo: document.body, global: {
    plugins: [router, { install: setupSoybeanComponents }], components: { AppSelect },
    stubs: { DispatchHistoryTrend: true, teleport: true },
  } })
  await flushPromises()
  return { wrapper, router, calls, reads: (path: string) => calls.filter(call => call.path === path),
    async chooseProject(id: string) {
      wrapper.getComponent(NAutoComplete).vm.$emit('select', id)
      await flushPromises()
    },
    async click(label: string) {
      const button = wrapper.findAll('button').find(item => item.text() === label)
      if (!button) throw new Error(`Missing button ${label}`)
      await button.trigger('click')
      await flushPromises()
    },
  }
}


export function selectedCount(page: Awaited<ReturnType<typeof open>>): number {
  return Number(page.wrapper.get('.download-batch-toolbar strong').text())
}
