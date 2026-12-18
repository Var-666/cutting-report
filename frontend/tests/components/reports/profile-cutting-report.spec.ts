// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import { reportCache } from '@/api/reportCache'
import { offsetReportDate, reportToday } from '@/api/reportDates'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import AdminPageView from '@/layouts/AdminPageView.vue'
import ProfileCuttingReportView from '@/views/ProfileCuttingReportView.vue'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'

enableAutoUnmount(afterEach)
afterEach(() => {
  reportCache.clear()
  resetDeviceContext()
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
})

test('queries the selected device and date, pages through lots, and keeps the last report on error', async () => {
  const line = {
    id: 'profile-a', name: '型材切割', type: 'profile_cutting' as const, enabled: true,
    type_name: '型材切割', source_key: 'profile-db', capabilities: ['reports'], home_path: '/admin/profile-cutting/reports',
  }
  setDeviceCatalog({ default_device_id: line.id, items: [line] })
  stubTableLayout()
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  const requests: URLSearchParams[] = []
  const monthlyRequests: URLSearchParams[] = []
  const analysisRequests: unknown[] = []
  let version = 'stale-version'
  let mode: 'rows' | 'error' | 'empty' | 'offline' = 'rows'
  let release!: () => void
  const initial = new Promise<void>(resolve => { release = resolve })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel')) return Response.json({})
    expect(new Headers(init?.headers).get('X-Production-Line')).toBe(line.id)
    if (url.pathname.endsWith('/analysis')) {
      analysisRequests.push(JSON.parse(String(init?.body)))
      if (version === 'stale-version') {
        version = 'fixture-version'
        return Response.json({ detail: '型材切割报表已更新，请刷新报表后重新生成分析' }, { status: 409 })
      }
      return Response.json({ success: true, data: {
        status: 'success', mode: 'model', overview: '午间完工较集中。', features: '需核对零件数。',
        alerts: '有待核对套料。', suggestions: '查当班记录。', facts: [], data_version: 'fixture-version',
        generated_at: null, cached: false,
      } })
    }
    const meta = { report_data: {
      line_id: line.id, report_type: 'profile-cutting:lots', data_version: version,
      data_as_of: new Date().toISOString(), refreshed_at: new Date().toISOString(),
      expires_at: new Date(Date.now() + 300_000).toISOString(),
      source: 'snapshot', stale: false, refreshing: false, refresh_failed: false,
    } }
    const activity = { observed_seconds: 180, expected_seconds: 3600, coverage: 5, unidentified_samples: 3, recovered_parts: 1,
      completed_parts: 2, abnormal_parts: 0, unfinished_parts: 0, part_length_m: 1.25,
      running: 120, idle: 60, paused: 0, alarm: 0, stopped: 0, powered: 0, utilization: 66.67 }
    if (url.pathname.endsWith('/monthly')) {
      monthlyRequests.push(url.searchParams)
      const totals = { activity, lot_count: 2, part_count: 1, cut_length_m: 1.5, hole_count: 0, review_count: 1 }
      return Response.json({ success: true, data: { meta, start: '2026-01-01', end: '2026-12-04',
        summary: totals, rows: [{ period: '2026-12-01T00:00:00', ...totals }] } })
    }
    expect(url.pathname).toBe('/api/v1/profile-cutting/report')
    const query = url.searchParams
    requests.push(query)
    await initial
    if (mode === 'error') return Response.json({ detail: '源库暂不可用' }, { status: 503 })
    const page = Number(query.get('page'))
    const total = mode === 'empty' ? 0 : 2
    const trend = Array.from({ length: 16 }, (_, index) => ({
      period: `${query.get('start')}T${String(8 + index).padStart(2, '0')}:00:00`,
      activity: index ? { ...activity, completed_parts: 0, part_length_m: 0, running: 0, idle: 0, utilization: null } : activity,
      lot_count: index === 0 ? 2 : 0, part_count: index === 0 ? 1 : 0,
      cut_length_m: index === 0 ? 1.5 : 0, hole_count: index === 0 ? null : 0, review_count: index === 0 ? 1 : 0,
    }))
    return Response.json({ success: true, data: {
      start: query.get('start'), end: query.get('end'), page, page_size: 1, total, meta,
      analysis_enabled: mode === 'rows', analysis_unavailable_reason: mode === 'offline' ? '智能分析模型尚未启用' : null,
      data_version: version, granularity: 'hour',
      trend: total ? trend : [],
      summary: { activity: total ? activity : { ...activity, completed_parts: 0, unidentified_samples: 0, recovered_parts: 0, coverage: 0, utilization: null }, lot_count: total, part_count: total, cut_length_m: total, hole_count: 0, review_count: total ? 1 : 0 },
      last_sample: total ? `${query.get('start')}T08:00:00` : null,
      timeline: total ? [{ device: '1', start: `${query.get('start')}T08:00:00`, end: `${query.get('start')}T08:02:00`, state: 1 }] : [],
      task_total: total, active_count: 1, exception_count: 0, task_status: query.get('task_status'), items: [],
      tasks: total ? [{ lot_no: `套料-${page}`, task_names: page === 1 ? ['左端切割', '右端切割'] : ['打孔'],
        ship_name: '样例船', ship_no: 'H-01', section_no: page === 1 ? 'B02' : null,
        started_at: `${query.get('start')}T07:50:00`, completed_at: `${query.get('start')}T08:00:00`,
        last_seen: '2026-12-01T08:00:00', carried: page === 2,
        part_count: 4, completed_parts: 2, remaining_parts: 2, completion_percent: 50, period_parts: 1, status: query.get('task_status') || 'active', cut_length_m: 1.5, hole_count: 0, needs_review: true }] : [],
    } })
  })
  const router = createRouter({ history: createMemoryHistory(),
    routes: [{ path: '/', name: 'profile-cutting-report', component: ProfileCuttingReportView },
      { path: '/admin/settings/model-usage', name: 'model-usage', component: { template: '<div />' } }] })
  await router.push('/')
  const wrapper = mount(AdminPageView, {
    props: { ready: true, deviceId: line.id, devicePage: true, transitionName: '' },
    attachTo: document.body,
    global: { plugins: [createPinia(), router], components: { AppDatePicker, AppSelect },
      stubs: { teleport: true, ReportChart: true } },
  })
  expect(wrapper.text()).toContain('正在读取型材切割报表')
  await flushPromises()
  const today = reportToday()
  expect(Object.fromEntries(requests[0])).toEqual({ start: today, end: today, page: '1' })
  release()
  await flushPromises()
  expect(wrapper.get('h1').text()).toBe('型材切割生产报表')
  expect(wrapper.findAll('.report-kpi-grid .home-kpi__title').map(node => node.text())).toEqual(['完工零件', '完工原料', '零件切割长度', '运行时长'])
  const details = wrapper.findAll('section[aria-labelledby]').find(section => section.find('h2').text() === '套料生产明细')!
  expect(wrapper.get('form[aria-label="型材切割查询条件"]').text()).not.toMatch(/图表类型|导出/)
  expect(details.findAll('th').slice(0, 4).map(cell => cell.text())).toEqual(['船名', '船号', '分段号', '任务名称'])
  expect(details.findAll('tbody td').slice(0, 4).map(cell => cell.text())).toEqual(['样例船', 'H-01', 'B02', '左端切割、右端切割'])
  expect(details.text()).toContain('套料-1')
  expect(details.text()).toContain('50.0%')
  expect(wrapper.get('[aria-label="设备运行时间分布"]').text()).toContain('00:02:00')
  expect(wrapper.get('.report-kpi-grid').text()).not.toContain('日历覆盖率')
  expect(wrapper.text()).toContain('其中返工完成 1 件')
  expect(wrapper.text()).toContain('3 条零件状态记录')
  expect(wrapper.text()).toContain('未覆盖 00:57:00')
  expect(wrapper.find('[aria-label="采集时段稼动率：66.67 %"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('开始时间')
  expect(wrapper.text()).toContain('结束时间')
  expect(wrapper.text()).toContain('07:50:00')
  expect(wrapper.text()).toContain('08:00:00')
  expect(wrapper.text()).toContain('1 份原料有待核对指标')
  expect(wrapper.text()).toContain('午间完工较集中')
  expect(wrapper.find('[aria-label="生产趋势，完工零件"]').exists()).toBe(true)
  expect(wrapper.findAll('button[aria-label$="趋势数据表"]')).toHaveLength(0)
  const requestCount = requests.length
  const selector = wrapper.findAllComponents({ name: 'AppSelect' }).find(control => control.find('[aria-label="生产趋势指标"]').exists())!
  selector.vm.$emit('update:modelValue', 'hole_count')
  await flushPromises()
  expect(wrapper.text()).toContain('暂无可绘制的数据')
  selector.vm.$emit('update:modelValue', 'part_length_m')
  await flushPromises()
  expect(requests).toHaveLength(requestCount)
  expect(wrapper.find('[aria-label="生产趋势，零件切割长度"]').exists()).toBe(true)
  expect(wrapper.find('[aria-label="设备运行趋势，运行"]').exists()).toBe(true)
  await wrapper.get('[aria-label="设备运行趋势指标"]').findAll('label').find(label => label.text() === '待机')!.trigger('click')
  expect(wrapper.find('[aria-label="设备运行趋势，待机"]').exists()).toBe(true)
  expect(wrapper.find('[role="img"][aria-label="月度整料切割长度趋势"]').exists()).toBe(true)
  expect(wrapper.find('[aria-label="月度趋势指标"]').exists()).toBe(false)
  expect(wrapper.findAll('h2').map(heading => heading.text()).slice(-3)).toEqual(['套料生产明细', '近 12 个月生产统计', '智能分析'])
  expect(wrapper.text()).toContain('2026年12月')
  expect(analysisRequests).toEqual(['stale-version', 'fixture-version'].map(data_version => ({
    start: today, end: today, data_version, force: false,
  })))
  expect(Object.fromEntries(requests[1])).toEqual(Object.fromEntries(requests[0]))

  await details.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(requests.at(-1)?.get('page')).toBe('2')
  expect(details.text()).toContain('结转在制')
  expect(router.currentRoute.value.query).toEqual({ start: today, end: today, page: '2' })
  expect(details.findAll('tbody td').slice(0, 4).map(cell => cell.text())).toEqual(['样例船', 'H-01', '—', '打孔'])
  expect(analysisRequests).toHaveLength(2)
  await details.get('button[aria-label="第 1 页"]').trigger('click')
  await flushPromises()
  expect(details.text()).toContain('左端切割、右端切割')
  await details.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(requests).toHaveLength(3)
  expect(monthlyRequests).toHaveLength(1)

  mode = 'error'
  await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
  await wrapper.findAll('button').find(button => button.text() === '最近 7 天')!.trigger('click')
  expect(requests).toHaveLength(3)
  await wrapper.findAll('button').find(button => button.text() === '应用')!.trigger('click')
  await flushPromises()
  expect(Object.fromEntries(requests.at(-1)!)).toEqual({ start: offsetReportDate(today, -6), end: today, page: '1' })
  expect(wrapper.text()).toContain('源库暂不可用')
  expect(details.text()).toContain('打孔')

  mode = 'empty'
  await wrapper.findAll('button').find(button => button.text() === '重试')!.trigger('click')
  await flushPromises()
  expect(details.text()).toContain('所选日期内暂无套料任务')
  expect(details.text()).not.toContain('打孔')
  expect(wrapper.find('[aria-label="完工零件：暂无数据"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('暂无可绘制的数据')
  expect(wrapper.get('[aria-label="设备运行时间分布"]').text()).toContain('暂无设备采集记录')
  expect(requests.at(-1)?.get('refresh')).toBe('true')
  expect(monthlyRequests.at(-1)?.get('refresh')).toBe('true')

  mode = 'offline'
  await wrapper.get('form[aria-label="型材切割查询条件"]').trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain('完工最多的时段为08:00')
  expect(wrapper.text()).toContain('智能分析模型尚未启用')
  expect(wrapper.get('a[href="/admin/settings/model-usage"]').text()).toBe('查看模型配置')
  expect(analysisRequests).toHaveLength(2)
  await details.get('[aria-label="任务状态"]').findAll('label')[1].trigger('click')
  await flushPromises()
  expect(requests.at(-1)?.get('task_status')).toBe('active')
  expect(router.currentRoute.value.query.task_status).toBe('active')
  expect(requests.at(-1)?.get('page')).toBe('1')

  const current = router.currentRoute.value.fullPath
  const counts = () => [requests.length, monthlyRequests.length, analysisRequests.length]
  const before = counts()
  await router.push('/admin/settings/model-usage')
  await flushPromises()
  expect(wrapper.find('.report-kpi-grid').exists()).toBe(false)
  await router.push(current)
  await flushPromises()
  expect(wrapper.get('.report-kpi-grid').findAll('.home-kpi')).toHaveLength(4)
  expect(counts()).toEqual(before)
  await router.push('/admin/settings/model-usage')
  reportCache.clear()
  await router.push(current)
  await flushPromises()
  expect(requests).toHaveLength(before[0] + 1)
  expect(monthlyRequests).toHaveLength(before[1] + 1)
  expect(requests.at(-1)?.has('refresh')).toBe(false)
  expect(requests.at(-1)?.get('task_status')).toBe('active')
})
