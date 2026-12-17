// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NButton, NDatePicker } from 'naive-ui'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, type LocationQueryRaw } from 'vue-router'
import type { VueWrapper } from '@vue/test-utils'
import { cuttingLine, deferred } from '../../fixtures/type-fixtures'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import { reportCache } from '@/api/reportCache'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import ReportForm from '@/components/reports/ReportForm.vue'
import ReportJobStatus from '@/components/reports/ReportJobStatus.vue'
import ReportCenterView from '@/views/ReportCenterView.vue'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'

enableAutoUnmount(afterEach)
beforeEach(() => {
  setDeviceCatalog({ default_device_id: 'Cutter02', items: [cuttingLine('Cutter02')] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-09-01T04:00:00Z'))
})
afterEach(() => {
  vi.useRealTimers()
  reportCache.clear()
  resetDeviceContext()
})

const readOptions = (items: string[]) => Response.json({ success: true, data: { items } })
const components = { AppSelect, AppDatePicker, NButton }

type FormWrapper = Pick<VueWrapper, 'findAllComponents' | 'getComponent' | 'vm'>

function select(wrapper: FormWrapper, label: string) {
  const control = wrapper.findAllComponents({ name: 'AppSelect' })
    .find(item => item.element.closest('label')?.textContent?.startsWith(label))
  if (!control) throw new Error(`Missing report field ${label}`)
  return control
}

async function choose(wrapper: FormWrapper, label: string, value: string) {
  select(wrapper, label).vm.$emit('update:modelValue', value)
  await wrapper.vm.$nextTick()
}

async function chooseDate(wrapper: FormWrapper, value: string) {
  wrapper.getComponent(NDatePicker).vm.$emit('update:formatted-value', value)
  await wrapper.vm.$nextTick()
}

type CenterOptions = {
  query?: LocationQueryRaw
  readHistory?: (params: URLSearchParams) => Response | Promise<Response>
  readStatus?: (signal: AbortSignal | null | undefined) => Response | Promise<Response>
}

type OptionRequest = {
  type: string | undefined
  date: string | null
  project: string | null
  signal: AbortSignal | null | undefined
  finish: (items: string[]) => void
  fail: (detail: string) => void
}

async function center({ query = {}, readHistory, readStatus }: CenterOptions = {}) {
  const pending: OptionRequest[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel')) return Response.json({})
    if (url.pathname === '/api/v1/reports/batch-42/status' && readStatus) return readStatus(init?.signal)
    if (url.pathname === '/api/v1/reports' && readHistory) return readHistory(url.searchParams)
    if (url.pathname === '/api/v1/reports') {
      return Response.json({ success: true, data: { items: [], total: 0, page: 1, page_size: 10 } })
    }
    const type = url.pathname.split('/').at(-1)
    expect(url.pathname).toMatch(/^\/api\/v1\/options\/(projects|ships)$/)
    expect(url.searchParams.get('device_id')).toBe('Cutter02')
    return new Promise<Response>(resolve => pending.push({
      type, date: url.searchParams.get('report_date'), project: url.searchParams.get('project_code'), signal: init?.signal,
      finish: items => resolve(readOptions(items)), fail: detail => resolve(Response.json({ detail }, { status: 502 })),
    }))
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/reports', name: 'report-center', component: ReportCenterView },
  ] })
  await router.push({ path: '/reports', query })
  const wrapper = mount(ReportCenterView, { global: { plugins: [router], components } })
  const form = wrapper.getComponent(ReportForm)
  await choose(form, '报告类型', 'workshop')
  await flushPromises()
  return { wrapper, pending, router, form }
}

test('report status provides a user-facing label when AI is unavailable', () => {
  const wrapper = mount(ReportJobStatus, { props: { job: {
    report_id: 'finished', report_type: 'leadership', status: 'completed', task_count: 8, ai_status: 'unavailable',
  } }, global: { components } })
  expect(wrapper.text()).toContain('8 个任务 · AI 暂不可用')
})

test('switching the report date cancels both old reads and a slow response cannot restore old options', async () => {
  const { form, pending } = await center()
  await chooseDate(form, '2026-09-02')
  expect(pending.map(call => [call.type, call.date])).toEqual([
    ['ships', '2026-09-01'], ['projects', '2026-09-01'], ['ships', '2026-09-02'], ['projects', '2026-09-02'],
  ])
  expect(pending.slice(0, 2).every(call => call.signal?.aborted)).toBe(true)
  pending[2].finish(['新船名'])
  pending[3].finish(['新工程'])
  pending[0].finish(['旧船名'])
  pending[1].finish(['旧工程'])
  await flushPromises()
  expect(select(form, '工程号').text()).toContain('新工程')
  expect(select(form, '船名').text()).toContain('新船名')
  const options = form.findAll('select option').map(option => option.text())
  expect(options).not.toContain('旧船名')
  expect(options).not.toContain('旧工程')
  expect(form.props('projectsLoading')).toBe(false)
  expect(form.props('shipsLoading')).toBe(false)
})

test('latest project-scoped ship options win over both all-project and old-project requests', async () => {
  const { form, wrapper, pending } = await center()
  pending[1].finish(['A', 'B'])
  await flushPromises()
  await choose(form, '工程号', 'A')
  await choose(form, '工程号', 'B')
  expect(pending.filter(call => call.type === 'ships').map(call => call.project)).toEqual([null, 'A', 'B'])
  expect(pending[0].signal?.aborted).toBe(true)
  expect(pending[2].signal?.aborted).toBe(true)
  pending[3].finish(['B船'])
  pending[2].fail('旧工程错误')
  pending[0].finish(['所有工程船名'])
  await flushPromises()
  expect(select(form, '船名').text()).toContain('B船')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(form.findAll('select option').map(option => option.text())).not.toContain('所有工程船名')
})

test('new option failures clear stale choices and a later successful date recovers', async () => {
  const { form, wrapper, pending } = await center()
  pending[0].finish(['旧船名'])
  pending[1].finish(['旧工程'])
  await flushPromises()
  await chooseDate(form, '2026-09-02')
  const staleOptions = form.findAll('select option').map(option => option.text())
  expect(staleOptions).not.toContain('旧船名')
  expect(staleOptions).not.toContain('旧工程')
  pending[2].fail('船名暂不可用')
  pending[3].fail('工程暂不可用')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('暂不可用')
  const failedOptions = form.findAll('select option').map(option => option.text())
  expect(failedOptions).not.toContain('旧船名')
  expect(failedOptions).not.toContain('旧工程')
  await chooseDate(form, '2026-09-03')
  pending[4].finish(['恢复的船名'])
  pending[5].finish(['恢复的工程'])
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(form.text()).toContain('恢复的船名')
  expect(form.text()).toContain('恢复的工程')
})

test('leaving the report center aborts both option requests', async () => {
  const { wrapper, pending } = await center()
  expect(pending).toHaveLength(2)
  wrapper.unmount()
  expect(pending.every(call => call.signal?.aborted)).toBe(true)
  for (const request of pending) request.finish(['迟到的结果'])
  await flushPromises()
})

test('the form clears dependent filters once on date change and submits project number and ship name separately', async () => {
  const form = mount(ReportForm, { props: { projects: ['CMYZ0170'], ships: ['18600DWT-02'] }, global: { components } })
  expect(select(form, '报告类型').props('modelValue')).toBe('leadership')
  await choose(form, '报告类型', 'workshop')
  await choose(form, '工程号', 'CMYZ0170')
  await choose(form, '船名', '18600DWT-02')
  await chooseDate(form, '2026-09-02')
  expect(select(form, '工程号').props('modelValue')).toBe('')
  expect(select(form, '船名').props('modelValue')).toBe('')
  expect(form.emitted('date-change')).toEqual([['2026-09-01'], ['2026-09-02']])
  expect(form.emitted('project-change')).toEqual([[{ reportDate: '2026-09-01', projectCode: 'CMYZ0170' }]])
  await choose(form, '工程号', 'CMYZ0170')
  await choose(form, '船名', '18600DWT-02')
  await form.trigger('submit')
  expect(form.emitted('submit')?.[0]?.[0]).toEqual({
    report_type: 'workshop', report_date: '2026-09-02',
    project_code: 'CMYZ0170', ship_no: '18600DWT-02', parameters: { chart_type: 'bar_line' },
  })
  await choose(form, '报告类型', 'leadership')
  await chooseDate(form, '2026-08')
  expect(form.emitted('date-change')?.at(-1)).toEqual(['2026-08-01'])
  await form.trigger('submit')
  expect(form.emitted('submit')?.at(-1)?.[0]).toMatchObject({ report_type: 'leadership', report_date: '2026-08-01', project_code: null, ship_no: null })
})

test('report history restores the linked page, keeps its fixed page size and preserves unrelated URL filters', async () => {
  stubTableLayout()
  const requests: [number, number][] = []
  const { wrapper, router } = await center({
    query: { page: '2', page_size: '99', source: 'notice' },
    readHistory(params) {
      const page = Number(params.get('page'))
      requests.push([page, Number(params.get('page_size'))])
      return Response.json({ success: true, data: {
        page, page_size: 10, total: 30,
        items: [{ report_id: `report-${page}`, report_title: `列表第 ${page} 页`, report_type: 'workshop', status: 'failed' }],
      } })
    },
  })
  expect(requests).toEqual([[2, 10]])
  expect(wrapper.text()).toContain('列表第 2 页')
  await wrapper.get('button[aria-label="第 3 页"]').trigger('click')
  await flushPromises()
  expect(requests).toEqual([[2, 10], [3, 10]])
  expect(wrapper.text()).toContain('列表第 3 页')
  expect(router.currentRoute.value.query).toEqual({ page: '3', source: 'notice' })
  router.back()
  await flushPromises()
  expect(wrapper.text()).toContain('列表第 2 页')
})

test('leaving an active report job aborts its status poll and ignores the late result', async () => {
  vi.useRealTimers()
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'], now: new Date('2026-09-01T04:00:00Z') })
  const reads: (AbortSignal | null | undefined)[] = []
  const status = deferred<Response>()
  const { wrapper } = await center({
    query: { job: 'batch-42' },
    readStatus(signal) {
      reads.push(signal)
      if (reads.length === 1) return Response.json({ success: true, data: {
        report_id: 'batch-42', report_type: 'workshop', status: 'querying', stage_message: '正在查询数据',
      } })
      return status.promise
    },
  })
  expect(wrapper.text()).toContain('正在查询数据')
  await vi.advanceTimersByTimeAsync(1000)
  expect(reads).toHaveLength(2)
  wrapper.unmount()
  expect(reads[1]?.aborted).toBe(true)
  status.resolve(Response.json({ success: true, data: { report_id: 'batch-42', status: 'completed' } }))
  await vi.advanceTimersByTimeAsync(5000)
  expect(reads).toHaveLength(2)
})

test('job progress backs off after a temporary failure and stops after completion', async () => {
  vi.useRealTimers()
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'], now: new Date('2026-09-01T04:00:00Z') })
  let reads = 0
  let pages = 0
  const { wrapper } = await center({
    query: { job: 'batch-42' },
    readHistory() {
      pages++
      return Response.json({ success: true, data: { items: [], page: 1, total: 0, page_size: 10 } })
    },
    readStatus() {
      if (++reads === 1) return Response.json({ detail: 'busy' }, { status: 503 })
      return Response.json({ success: true, data: { report_id: 'batch-42', status: 'completed' } })
    },
  })
  await vi.advanceTimersByTimeAsync(4999)
  expect(reads).toBe(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(reads).toBe(2)
  expect(pages).toBe(2)
  await vi.advanceTimersByTimeAsync(10000)
  expect(reads).toBe(2)
  wrapper.unmount()
})
