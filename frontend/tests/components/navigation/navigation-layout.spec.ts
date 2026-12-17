// @vitest-environment jsdom

import { mountSelection } from './navigation-fixtures'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, test, vi } from 'vitest'
import { defineComponent, h, onUnmounted } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { getDeviceId, resetDeviceContext } from '@/api/deviceContext'
import { getDeviceCatalog, getProductionLines } from '@/api/devices'
import { reportToday } from '@/api/reportDates'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import AdminLayout from '@/layouts/AdminLayout.vue'
import SearchModal from '@/layouts/modules/global-search/components/SearchModal.vue'
import WorkerLayout from '@/layouts/WorkerLayout.vue'
import { setupI18n } from '@/locales'
import router from '@/router'
import { useAppStore } from '@/store/modules/app'
import { loadDevices } from '@/state/devices'
import { useRouteStore } from '@/store/modules/route'
import { useThemeStore } from '@/store/modules/theme'
import { setupSoybeanComponents } from '@/vendor/soybean-admin/components'
import SystemHomeView from '@/views/SystemHomeView.vue'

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
  const { default: ThemeTabs } = await import('@/layouts/modules/ThemeTabs.vue')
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
