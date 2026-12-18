// @vitest-environment jsdom

import { catalog, mountSelection } from './navigation-fixtures'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, test, vi } from 'vitest'
import { defineComponent, ref } from 'vue'
import { getAutomationStatus, saveAutomationSchedule } from '@/api/automation'
import { getDatabaseConfiguration, saveDatabaseConfiguration, testWeldingConnection } from '@/api/configuration'
import { getDeviceId, registerDeviceSwitchQuery, selectDevice, setDeviceCatalog } from '@/api/deviceContext'
import { useAutomationSchedules } from '@/composables/useAutomationSchedules'
import router from '@/router'
import { session } from '@/state/session'
import { useRouteStore } from '@/store/modules/route'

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

test('shared modules keep their navigation selection and their own secondary menus', async () => {
  const menus = useRouteStore(createPinia())
  await mountSelection().enterLine('weld-a')
  for (const [path, key, secondary] of [
    ['/admin/home', 'admin-home', false],
    ['/admin/pdm-statistics', 'pdm-statistics', false],
    ['/admin/automation', 'automation', false],
    ['/admin/alarms', 'alarm-center', false],
    ['/admin/settings/database', '/admin/settings', true],
  ] as const) {
    await router.push(path)
    expect(menus.primaryKey).toBe(key)
    expect(menus.secondaryMenus.length > 0).toBe(secondary)
    expect(getDeviceId()).toBe('weld-a')
  }
  expect(menus.primaryMenus.map(menu => menu.key)).not.toContain('/admin/operations')
  expect(router.hasRoute('operations')).toBe(false)
  await router.push('/admin/settings')
  expect(router.currentRoute.value.path).toBe('/admin/settings/database')
  expect(menus.secondaryMenus.map(menu => menu.key)).toContain('database-monitors')
  expect(menus.secondaryMenus.map(menu => menu.key)).not.toContain('configuration-diagnostics')
  expect(router.hasRoute('configuration-diagnostics')).toBe(false)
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
  await router.push('/admin/settings/database-monitors')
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

test('retired history bookmarks retain the production line and open its report without job parameters', async () => {
  expect(router.hasRoute('report-center')).toBe(false)
  expect(router.hasRoute('welding-report-history')).toBe(false)
  await router.push('/admin/reports/center?line=cut-b&job=test&page=2')
  expect(router.currentRoute.value.name).toBe('leadership-report')
  expect(router.currentRoute.value.query).toEqual({ line: 'cut-b' })
  await router.push('/admin/welding/reports/history?line=weld-a&job=test')
  expect(router.currentRoute.value.name).toBe('welding-report')
  expect(router.currentRoute.value.query).toEqual({ line: 'weld-a' })
})
