// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { defineComponent, h, onUnmounted, ref } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { getAutomationStatus, saveAutomationSchedule } from '../src/api/automation'
import { getDatabaseConfiguration, saveDatabaseConfiguration, testWeldingConnection } from '../src/api/configuration'
import { getDeviceId, registerDeviceSwitchQuery, resetDeviceContext, selectDevice, setDeviceCatalog } from '../src/api/deviceContext'
import { getDeviceCatalog, getProductionLines } from '../src/api/devices'
import { reportToday } from '../src/api/reportDates'
import AppDatePicker from '../src/components/AppDatePicker.vue'
import AppSelect from '../src/components/AppSelect.vue'
import { useAutomationSchedules } from '../src/composables/useAutomationSchedules'
import { useDeviceSelection } from '../src/composables/useDeviceSelection'
import AdminLayout from '../src/layouts/AdminLayout.vue'
import SearchModal from '../src/layouts/modules/global-search/components/search-modal.vue'
import WorkerLayout from '../src/layouts/WorkerLayout.vue'
import { setupI18n } from '../src/locales'
import router from '../src/router'
import { useAppStore } from '../src/state/app'
import { loadDevices } from '../src/state/devices'
import { session } from '../src/state/session'
import { useRouteStore } from '../src/store/modules/route'
import { useThemeStore } from '../src/store/modules/theme'
import type { DeviceCatalog } from '../src/types/devices'
import { setupSoybeanComponents } from '../src/vendor/soybean-admin/components'
import SystemHomeView from '../src/views/SystemHomeView.vue'

vi.mock('vue-router', async importOriginal => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return { ...actual, createWebHistory: actual.createMemoryHistory }
})

vi.mock('../src/api/devices', () => ({ getProductionLines: vi.fn(), getDeviceCatalog: vi.fn() }))
vi.mock('../src/layouts/AdminPageView.vue', () => ({ default: { name: 'AdminPageView', render: () => null } }))

const catalog: DeviceCatalog = {
  default_device_id: 'cut-a',
  items: [
    { id: 'cut-a', type: 'cutting', name: '切割A', type_name: '切割', source_key: 'cutting', capabilities: [], home_path: '/admin/cutting/home', enabled: true },
    { id: 'cut-b', type: 'cutting', name: '切割B', type_name: '切割', source_key: 'cutting', capabilities: [], home_path: '/admin/cutting/home', enabled: true },
    { id: 'weld-a', type: 'welding', name: '焊接A', type_name: '焊接', source_key: 'welding', capabilities: [], home_path: '/admin/welding/reports', enabled: true },
  ],
}

enableAutoUnmount(afterEach)
beforeEach(async () => {
  vi.stubGlobal('scrollTo', vi.fn())
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, writable: true, value: vi.fn() })
  Object.defineProperty(Element.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() })
  session.ready = true
  session.user = { user_id: 'admin', username: 'admin', display_name: '管理员', role: 'admin', active: true }
  vi.mocked(getProductionLines).mockResolvedValue({ ...catalog, revision: 1, catalog: { lines: catalog.items } })
  vi.mocked(getDeviceCatalog).mockResolvedValue({ ...catalog, items: catalog.items.filter(line => line.type === 'cutting') })
  await router.push('/admin/home')
})
afterEach(() => {
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
  resetDeviceContext()
  localStorage.clear()
})

test('dispatch resolves a cutting line after visiting welding, including direct links', async () => {
  await router.push('/admin/welding/reports?line=weld-a')
  expect(getDeviceId()).toBe('weld-a')
  await router.push('/admin/cutting-dispatch?line=cut-b')
  expect(getDeviceId()).toBe('cut-b')
  await router.push('/admin/welding/reports?line=weld-a')
  await router.push('/admin/cutting-dispatch')
  expect(router.currentRoute.value.query.line).toBe('cut-a')
  expect(getDeviceId()).toBe('cut-a')
})

function mountSelection() {
  let selection: ReturnType<typeof useDeviceSelection> | undefined
  mount(defineComponent({
    setup() {
      selection = useDeviceSelection()
      return () => null
    },
  }), { global: { plugins: [router] } })
  if (!selection) throw new Error('Device selection did not mount')
  return selection
}

test('the home overview loads profile cutting this month and opens its report', async () => {
  const profile = {
    id: 'profile-cutting', type: 'profile_cutting' as const, name: '型材切割', type_name: '型材切割',
    source_key: 'profile-cutting-production', capabilities: ['reports'], home_path: '/admin/profile-cutting/reports',
    enabled: true,
  }
  vi.mocked(getProductionLines).mockResolvedValue({ default_device_id: profile.id, items: [profile], revision: 1, catalog: { lines: [profile] } })
  await loadDevices({ force: true, includeLines: true })
  const month = reportToday().slice(0, 7)
  const calls: { line: string | null; refresh: string | null }[] = []
  let finish: ((response: Response) => void) | undefined
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), location.origin)
    if (url.pathname.startsWith('/api/v1/operations/') || url.pathname.endsWith('/cancel')) return Response.json({})
    expect(url.pathname).toBe('/api/v1/profile-cutting/monthly')
    calls.push({ line: new Headers(init?.headers).get('X-Production-Line'), refresh: url.searchParams.get('refresh') })
    if (calls.length === 1) return new Promise<Response>(resolve => { finish = resolve })
    return Response.json({ success: true, data: {
      rows: [
        { period: `${month}-01T00:00:00`, lot_count: 5, cut_length_m: 12.345, part_count: null },
        { period: '2020-01-01T00:00:00', lot_count: 100, cut_length_m: 200, part_count: 300 },
      ],
      summary: { lot_count: 105, cut_length_m: 212.345, part_count: 300 },
      meta: { report_data: { data_as_of: `${month}-02T08:00:00+08:00`, stale: false, refreshing: false, refresh_failed: false, source: 'snapshot' } },
    } })
  })
  const pinia = createPinia()
  const wrapper = mount(SystemHomeView, { global: { plugins: [pinia, router] } })
  const card = () => wrapper.get('article[aria-label="型材切割"]')
  await flushPromises()
  expect(card().text()).toContain('正在读取本月生产数据')
  if (!finish) throw new Error('The monthly request was not sent')
  finish(Response.json({ detail: '暂时不可用' }, { status: 503 }))
  await flushPromises()
  expect(card().get('[role="alert"]').text()).toContain('生产数据读取失败')
  await card().get('button[aria-label="重试读取：型材切割"]').trigger('click')
  await flushPromises()
  expect(calls).toEqual([{ line: profile.id, refresh: null }, { line: profile.id, refresh: 'true' }])
  expect(card().findAll('.home-kpi').map(metric => metric.attributes('aria-label')))
    .toEqual(['完工原料：5 份', '切割长度：12.345 米', '套料零件：暂无数据'])
  expect(card().text()).toContain(`数据截至 ${month.replace('-', '年')}月02日 08:00:00`)
  expect(wrapper.get('.overview-period').text()).toContain(`${month.replace('-', '年')}月`)
  await card().get('button[aria-label="进入产线：型材切割"]').trigger('click')
  await vi.waitFor(() => expect(router.currentRoute.value.name).toBe('profile-cutting-report'), { timeout: 5000 })
  const menus = useRouteStore(pinia)
  expect(menus.primaryKey).toBe(`line:${profile.id}`)
  expect(menus.getSelectedMenuKeyPath(menus.primaryKey, menus.navigationMenus)).toEqual([`line:${profile.id}`])
})

test('global search opens the current keyword result when Enter immediately follows typing', async () => {
  const mountSearch = () => mount(SearchModal, {
    props: { show: true },
    global: {
      plugins: [router, createPinia(), { install: setupSoybeanComponents }, { install: setupI18n }],
      stubs: { teleport: true },
    },
  })
  const wrapper = mountSearch()
  const field = wrapper.get('input')
  await field.setValue('文件派发')
  await vi.waitFor(() => expect(wrapper.text()).toContain('文件派发'))
  await field.setValue('配置诊断')
  await field.trigger('keydown', { key: 'Enter' })
  await vi.waitFor(() => expect(router.currentRoute.value.name).toBe('configuration-diagnostics'))
  wrapper.unmount()
  const reopened = mountSearch()
  const reopenedField = reopened.get('input')
  await reopenedField.setValue('焊接')
  expect(reopened.text()).toContain('焊接A · 焊接生产报表')
  await reopenedField.trigger('keydown', { key: 'Enter' })
  await vi.waitFor(() => expect(router.currentRoute.value.query.line).toBe('weld-a'), { timeout: 4000 })
  expect(getDeviceId()).toBe('weld-a')
})

test('shared modules keep their navigation selection and their own secondary menus', async () => {
  const menus = useRouteStore(createPinia())
  await mountSelection().enterLine('weld-a')
  for (const [path, key, secondary] of [
    ['/admin/home', 'admin-home', false],
    ['/admin/pdm-statistics', 'pdm-statistics', false],
    ['/admin/automation', 'automation', false],
    ['/admin/alarms', 'alarm-center', false],
    ['/admin/settings/database', '/admin/settings', true],
    ['/admin/operations/logs', '/admin/operations', true],
  ] as const) {
    await router.push(path)
    expect(menus.primaryKey).toBe(key)
    expect(menus.secondaryMenus.length > 0).toBe(secondary)
    expect(getDeviceId()).toBe('weld-a')
  }
  expect(menus.secondaryMenus.map(menu => menu.key)).toContain('operations-incidents')
  await router.push('/admin/settings')
  expect(router.currentRoute.value.path).toBe('/admin/settings/database')
  expect(menus.secondaryMenus.map(menu => menu.key)).toContain('database-monitors')
  expect(menus.secondaryMenus.find(menu => menu.key === 'configuration-diagnostics')?.routePath)
    .toBe('/admin/settings/configuration-diagnostics')
  expect(menus.secondaryMenus.find(menu => menu.key === 'admin-accounts')?.routePath).toBe('/admin/settings/admins')
  await router.push('/admin/settings/automation?page=2')
  expect(router.currentRoute.value.fullPath).toBe('/admin/automation?page=2')
  expect(menus.primaryKey).toBe('automation')
})

test('switching lines updates the route, the visible capabilities and the request scope', async () => {
  const menus = useRouteStore(createPinia())
  const selection = mountSelection()
  await selection.enterLine('cut-a')
  expect(router.currentRoute.value.name).toBe('cutting-home')
  expect(menus.primaryKey).toBe('line:cut-a')
  expect(menus.secondaryMenus.map(menu => menu.key)).toContain('cutting-dispatch')
  await selection.enterLine('weld-a')
  expect(router.currentRoute.value.name).toBe('welding-report')
  expect(getDeviceId()).toBe('weld-a')
  expect(menus.primaryKey).toBe('line:weld-a')
  expect(menus.secondaryMenus).toEqual([])
  expect(menus.findMenu('line:weld-a', menus.navigationMenus)?.children).toBeUndefined()
  expect(menus.getSelectedMenuKeyPath(menus.primaryKey, menus.navigationMenus)).toEqual(['type:welding', 'line:weld-a'])
  await router.push('/admin/welding/home?start=2026-09-01&end=2026-09-02&device_no=0&project_no=P1')
  expect(router.currentRoute.value.path).toBe('/admin/welding/reports')
  expect(router.currentRoute.value.query).toEqual({ line: 'weld-a', start: '2026-09-01', end: '2026-09-02', device_no: '0', project_no: 'P1' })
  await selection.enterLine('weld-a')
  expect(router.currentRoute.value.query).toMatchObject({ device_no: '0', project_no: 'P1' })

  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
    Response.json({ success: true, data: {} }))
  await getDatabaseConfiguration('cut-b')
  await saveDatabaseConfiguration({ production: {}, worker: {}, file: {} }, 'cut-b')
  await testWeldingConnection({}, 'weld-a')
  await getAutomationStatus()
  await saveAutomationSchedule({ device_id: 'cut-a', name: '日报推送', report_type: 'workshop', recipients: [] })
  expect(fetch.mock.calls.map(([, init]) => new Headers(init?.headers).get('X-Production-Line')))
    .toEqual(['cut-b', 'cut-b', 'weld-a', '', ''])
  expect(fetch.mock.lastCall?.[1]?.body).toContain('"device_id":"cut-a"')
  expect(getDeviceId()).toBe('weld-a')
})

test('same-type switches preserve the applied query and cancelled navigation restores the old scope', async () => {
  const selection = mountSelection()
  await selection.enterLine('cut-b')
  await router.push('/admin/reports/workshop?start=2026-11-01&end=2026-11-02&chart=line&page=3&task=T1&task_line=cut-b')
  const stop = registerDeviceSwitchQuery('workshop-report', () => ({
    start: '2026-11-01', end: '2026-11-02', chart: 'line',
    page: undefined, task: undefined, task_line: undefined,
  }))
  try {
    await selection.enterLine('cut-a')
    expect(router.currentRoute.value.name).toBe('workshop-report')
    expect(router.currentRoute.value.query).toEqual({ line: 'cut-a', start: '2026-11-01', end: '2026-11-02', chart: 'line' })
    expect(getDeviceId()).toBe('cut-a')
    await selection.enterLine('cut-b')
    expect(getDeviceId()).toBe('cut-b')
    const removeGuard = router.beforeEach(() => false)
    try {
      await selection.enterLine('weld-a')
      expect(getDeviceId()).toBe('cut-b')
      expect(router.currentRoute.value.name).toBe('workshop-report')
    } finally { removeGuard() }
  } finally { stop() }
})

test('the admin menu toggles, switches modes and exposes a skip link to the main region', async () => {
  const pinia = createPinia()
  const theme = useThemeStore(pinia)
  useAppStore(pinia).siderCollapse = false
  theme.setThemeLayout('vertical-mix')
  const wrapper = mount(AdminLayout, {
    attachTo: document.body,
    global: {
      plugins: [pinia, router, { install: setupSoybeanComponents }, { install: setupI18n }],
      components: { AppSelect, AppDatePicker },
      stubs: { OperationsNotice: true, ThemeDrawer: true, ThemeTabs: true, ThemeSettings: true, ThemeHeaderTools: true },
    },
  })
  await flushPromises()
  const skip = wrapper.get('a[href="#admin-main"]')
  expect(skip.attributes('href')).toBe('#admin-main')
  const main = wrapper.get('#admin-main')
  expect(main.element.tagName).toBe('MAIN')
  expect(main.attributes('tabindex')).toBe('-1')
  const toggler = wrapper.get('button[aria-label="收起主导航"]')
  expect(toggler.attributes('aria-expanded')).toBe('true')
  await toggler.trigger('click')
  expect(wrapper.get('button[aria-label="展开主导航"]').attributes('aria-expanded')).toBe('false')
  await toggler.trigger('click')
  expect(toggler.attributes('aria-expanded')).toBe('true')
  await mountSelection().enterLine('weld-a')
  await vi.waitFor(() => {
    expect(wrapper.find('#admin-device-rail .n-menu-item-content--selected').text()).toContain('焊接A')
  }, { timeout: 3000 })
  expect(wrapper.get('.device-menu').attributes('aria-hidden')).toBe('true')
  theme.setThemeLayout('vertical')
  await flushPromises()
  expect(wrapper.get('#admin-navigation').get('.n-menu-item-content--selected').text()).toContain('焊接A')
  theme.setThemeLayout('horizontal')
  await flushPromises()
  expect(wrapper.find('button[aria-label="收起主导航"]').exists()).toBe(false)
  expect(wrapper.find('#admin-device-rail').exists()).toBe(false)

  theme.setThemeLayout('vertical')
  useAppStore(pinia).setMobile(true)
  useAppStore(pinia).siderCollapse = true
  await flushPromises()
  const open = wrapper.get('button[aria-label="展开菜单"]')
  await open.trigger('click')
  const drawer = wrapper.get('[role="dialog"][aria-label="管理员导航"]')
  expect(drawer.attributes('aria-modal')).toBe('true')
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  await flushPromises()
  expect(wrapper.find('[role="dialog"][aria-label="管理员导航"]').exists()).toBe(false)
})

test('worker navigation announces catalog failure, retries, and switches the task view without losing its URL', async () => {
  resetDeviceContext()
  let fail: (reason: Error) => void = () => {}
  vi.mocked(getDeviceCatalog).mockImplementationOnce(() => new Promise((_, reject) => { fail = reject }))
  const unmounted: string[] = []
  const tasks = defineComponent({
    setup() {
      const line = getDeviceId()
      onUnmounted(() => unmounted.push(line))
      return () => h('h1', `设备任务 ${line}`)
    },
  })
  const workerRouter = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/worker', component: WorkerLayout, children: [{ path: 'tasks', name: 'worker-tasks', component: tasks }] },
  ] })
  await workerRouter.push('/worker/tasks?project=P1')
  const wrapper = mount(RouterView, { global: { plugins: [workerRouter, createPinia(), { install: setupSoybeanComponents }] } })
  await flushPromises()
  const device = wrapper.get('[aria-label="当前设备"]')
  expect(device.get('[role="status"]').text()).toContain('正在读取设备')
  fail(new Error('设备服务离线'))
  await flushPromises()
  expect(device.get('[role="alert"]').text()).toContain('设备读取失败')
  await device.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('h1').text()).toBe('设备任务 cut-a')
  device.getComponent({ name: 'AppSelect' }).vm.$emit('update:modelValue', 'cut-b')
  await flushPromises()
  expect(unmounted).toEqual(['cut-a'])
  expect(wrapper.get('h1').text()).toBe('设备任务 cut-b')
  expect(workerRouter.currentRoute.value.fullPath).toBe('/worker/tasks?project=P1')
})

test('editing a scheduled report keeps its fixed device when the active cutting line changes', async () => {
  setDeviceCatalog(catalog)
  selectDevice('cut-b')
  let workflow: ReturnType<typeof useAutomationSchedules> | undefined
  mount(defineComponent({
    setup() {
      workflow = useAutomationSchedules({ hasUnsavedChanges: ref(false), message: ref(''), error: ref(''),
        refresh: async () => {}, confirm: async () => true })
      return () => null
    },
  }))
  if (!workflow) throw new Error('Automation workflow did not mount')
  const current = { ...workflow.form, schedule_id: 'fixed', device_id: 'cut-b', recipients: ['report@example.test'],
    next_run_at: '2026-08-18T10:00:00+08:00', last_run_at: null, last_status: null, created_by_id: 'admin',
    created_by_name: 'Administrator', created_at: '2026-08-17T10:00:00+08:00', updated_at: '2026-08-17T10:00:00+08:00' }
  workflow.editSchedule(current)
  selectDevice('cut-a')
  const requests: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    expect(String(input)).toBe('/api/v1/automation/schedules/fixed')
    expect(init?.method).toBe('PUT')
    requests.push(JSON.parse(String(init?.body)))
    return Response.json({ success: true, data: current })
  })
  expect(await workflow.submit()).toBe(true)
  expect(requests).toEqual([expect.objectContaining({ device_id: 'cut-b', recipients: ['report@example.test'] })])
  expect(getDeviceId()).toBe('cut-a')
})

test('report query changes preserve scroll and reuse the tab, then closing it returns to the previous page', async () => {
  const pinia = createPinia()
  const scrollPage = vi.fn()
  const scroll = vi.fn()
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scroll })
  const previous = document.createElement('main')
  previous.scrollTo = scrollPage
  previous.innerHTML = '<div></div>'
  const shell = document.createElement('div')
  shell.className = 'soybean-layout'
  shell.append(previous)
  document.body.append(shell)
  const { default: ThemeTabs } = await import('../src/layouts/modules/ThemeTabs.vue')
  const wrapper = mount(ThemeTabs, { attachTo: document.body, global: { plugins: [pinia, router, { install: setupSoybeanComponents }] } })
  try {
    await router.push('/admin/settings/database')
    await router.push('/admin/reports/leadership')
    await flushPromises()
    expect(scrollPage).toHaveBeenCalledWith({ top: 0 })
    scrollPage.mockClear()
    await router.push('/admin/reports/leadership?start_date=2026-10-01')
    await flushPromises()
    expect(scrollPage).not.toHaveBeenCalled()
    expect(wrapper.findAll('[role="tab"]').map(tab => tab.text())).toEqual(['首页', '数据库配置', '领导报表'])
    const active = wrapper.get<HTMLElement>('[role="tab"][aria-selected="true"]')
    expect(active.text()).toBe('领导报表')
    const databaseTab = wrapper.findAll('[role="tab"]').find(tab => tab.text() === '数据库配置')!
    active.element.focus()
    await active.trigger('keydown', { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(databaseTab.element)
    await databaseTab.trigger('keydown', { key: 'ArrowRight' })
    expect(document.activeElement).toBe(active.element)
    const removeGuard = router.beforeEach(() => false)
    try {
      await active.trigger('keydown', { key: 'Delete' })
      await flushPromises()
      expect(wrapper.get('[role="tab"][aria-selected="true"]').element).toBe(active.element)
      expect(document.activeElement).toBe(active.element)
    } finally { removeGuard() }
    useThemeStore(pinia).tab.closeTabByMiddleClick = false
    await active.trigger('mousedown', { button: 1 })
    expect(router.currentRoute.value.query.start_date).toBe('2026-10-01')
    useThemeStore(pinia).tab.closeTabByMiddleClick = true
    await active.trigger('mousedown', { button: 1 })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/admin/settings/database')
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('数据库配置')
    expect(document.activeElement).toBe(databaseTab.element)
  } finally {
    shell.remove()
    Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView')
  }
})

test('route guards use registered line identifiers and still enforce the user role', async () => {
  const controls = mountSelection()
  await router.push('/admin/welding/reports/daily')
  expect(router.currentRoute.value.name).toBe('welding-report')
  expect(router.currentRoute.value.query.line).toBe('weld-a')
  expect(getDeviceId()).toBe('weld-a')
  await controls.switchDevice('weld-a')
  expect(router.currentRoute.value.name).toBe('welding-report')
  expect(getDeviceId()).toBe('weld-a')
  await router.push('/admin/welding/analysis?start=2026-09-01&end=2026-09-02')
  expect(router.currentRoute.value.name).toBe('welding-report')
  expect(router.currentRoute.value.query).toMatchObject({ start: '2026-09-01', end: '2026-09-02' })
  await router.push('/admin/cutting/home')
  expect(router.currentRoute.value.name).toBe('cutting-home')
  await controls.switchDevice('cut-b')
  expect(router.currentRoute.value.name).toBe('cutting-home')
  expect(getDeviceId()).toBe('cut-b')
  await router.push('/admin/reports/leadership?line=cut-a&start=2026-12-01&end=2026-12-03')
  expect(getDeviceId()).toBe('cut-a')
  expect(router.currentRoute.value.query.line).toBe('cut-a')
  await router.push('/admin/reports/leadership?line=weld-a')
  expect(router.currentRoute.value.name).toBe('admin-home')
  expect(router.currentRoute.value.query.report_line_unavailable).toBe('1')
  expect(getDeviceId()).toBe('cut-a')
  await controls.enterLine('cut-b')
  session.user = { user_id: 'worker', username: 'worker', display_name: '工人', role: 'worker', active: true }
  await router.push('/admin/welding/reports/daily')
  expect(router.currentRoute.value.path).toBe('/worker/tasks')
  expect(getDeviceId()).toBe('cut-b')
  await router.push('/admin/settings/configuration-diagnostics')
  expect(router.currentRoute.value.path).toBe('/worker/tasks')
})

test('a pending device navigation keeps its filters and cannot be overlapped or applied after failure', async () => {
  const controls = mountSelection()
  await router.push('/admin/reports/workshop?project=P1')
  const removeQuery = registerDeviceSwitchQuery('workshop-report', () => ({ start_date: '2026-10-12' }))
  let resolveGuard: ((allowed: boolean) => void) | undefined
  const removeGuard = router.beforeEach(() => new Promise(resolve => { resolveGuard = resolve }))
  try {
    await controls.switchDevice('cut-a')
    expect(resolveGuard).toBeUndefined()
    const pending = controls.switchDevice('cut-b')
    await flushPromises()
    await controls.switchDevice('cut-b')
    expect(controls.switching.value).toBe(true)
    expect(getDeviceId()).toBe('cut-a')
    if (!resolveGuard) throw new Error('Switch did not start navigation')
    resolveGuard(true)
    await pending
    expect(getDeviceId()).toBe('cut-b')
    expect(controls.switching.value).toBe(false)
    expect(router.currentRoute.value.query).toMatchObject({ project: 'P1', start_date: '2026-10-12' })
  } finally {
    removeGuard()
    removeQuery()
  }

  const stopErrors = router.onError(() => {})
  const removeFailingGuard = router.beforeEach(() => { throw new Error('导航失败') })
  try {
    await expect(controls.switchDevice('weld-a')).rejects.toThrow('导航失败')
    expect(getDeviceId()).toBe('cut-b')
    expect(controls.switching.value).toBe(false)
    expect(router.currentRoute.value.name).toBe('workshop-report')
  } finally {
    removeFailingGuard()
    stopErrors()
  }
})
