// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'
import { loadRouteLocation } from 'vue-router'
import { listWorkshopRangeTasks } from '@/api/cutting'
import router, { logout } from '@/router'
import { deviceSwitchQuery, registerDeviceSwitchGuard, registerDeviceSwitchQuery } from '@/router/deviceSwitch'
import { deviceSelection, loadDevices } from '@/state/devices'
import { completeAuthentication, expireSession, session } from '@/state/session'
import { createPinia } from 'pinia'
import { useRouteStore } from '@/store/modules/route'
import { resetAppState, setMemberSession } from '../../fixtures/appState'
import { deferred } from '../../fixtures/requests'

const admin = { user_id: 'admin-1', role: 'admin' as const, username: 'admin', display_name: '管理员', active: true }
const lines = [
  { id: 'Cutter01', type: 'cutting' }, { id: 'Cutter02', type: 'cutting' },
  { id: 'Welder01', type: 'welding' }, { id: 'Profile01', type: 'profile_cutting' },
].map(line => ({ ...line, enabled: true, name: line.id, capabilities: ['reports'] }))

function respond(data: unknown) {
  return Response.json({ success: true, data })
}

function serveReports(options: { signedIn?: boolean; pending?: Promise<Response> } = {}) {
  const reads: { url: URL; line: string | null; signal?: AbortSignal | null }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    switch (url.pathname) {
      case '/api/v1/auth/status': return respond({ user: options.signedIn === false ? null : admin, setup_required: false })
      case '/api/v1/auth/logout': return respond({ logged_out: true })
      case '/api/v1/health': return respond({ status: 'ok' })
      case '/api/v1/production-lines': return respond({ default_device_id: 'Cutter01', items: lines })
      case '/api/v1/devices': return respond({ default_device_id: 'Cutter01', items: lines.slice(0, 2) })
    }
    if (url.pathname.endsWith('/cancel')) return respond({})
    reads.push({ url, line: new Headers(init?.headers).get('X-Production-Line'), signal: init?.signal })
    return options.pending ?? respond({ items: [], total: 0 })
  })
  return reads
}

// Compile the first navigation's lazy views before the timed tests share the router.
// Loading components alone runs neither navigation guards nor report requests.
beforeAll(async () => {
  await loadRouteLocation(router.resolve({ name: 'welding-report' }))
  await loadRouteLocation(router.resolve({ name: 'leadership-report' }))
})

beforeEach(() => {
  vi.stubGlobal('scrollTo', vi.fn())
})
afterEach(resetAppState)

test('恢复会话按重定向后的焊接产线及有效筛选预热，普通导航不再预热', async () => {
  const reads = serveReports()
  await router.push('/admin/welding/reports/jobs?line=Welder01&project_no=P1&device_no=0&page=9')
  expect(router.currentRoute.value.name).toBe('welding-report')
  await vi.waitFor(() => expect(reads).toHaveLength(1))
  const { url, line } = reads[0]
  expect(url.pathname).toBe('/api/v1/welding/workpieces')
  expect(line).toBe('Welder01')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({ project_no: 'P1', device_no: '0', page: '1' })
  await router.push('/admin/reports/leadership?line=Cutter01')
  await flushPromises()
  expect(reads).toHaveLength(1)
})

test('登录返回车间深链接时使用最终设备，预热和页面共享同一条区间请求', async () => {
  const pending = deferred<Response>()
  const reads = serveReports({ signedIn: false, pending: pending.promise })
  const destination = '/admin/reports/workshop?line=Cutter02&start=2026-09-01&end=2026-09-03&project=A&project=B'
  await router.push(destination)
  expect(router.currentRoute.value.name).toBe('login')
  await completeAuthentication(admin)
  await flushPromises()
  expect(reads).toHaveLength(0)
  await router.replace(String(router.currentRoute.value.query.redirect))
  await vi.waitFor(() => expect(reads).toHaveLength(1))
  expect(reads[0].line).toBe('Cutter02')
  expect(reads[0].url.pathname).toBe('/api/v1/workshop/range')
  expect(Object.fromEntries(reads[0].url.searchParams)).toMatchObject({
    device_id: 'Cutter02', start_date: '2026-09-01', end_date: '2026-09-03', project_name: 'A',
  })
  const page = listWorkshopRangeTasks({ startDate: '2026-09-01', endDate: '2026-09-03', projectName: 'A' })
  pending.resolve(respond({ items: [], total: 0 }))
  await expect(page).resolves.toMatchObject({ total: 0 })
  expect(reads).toHaveLength(1)
})

test('切换被拒绝时保留原设备和请求，允许后取消旧设备的后续能耗查询', async () => {
  const pending = deferred<Response>()
  const reads = serveReports({ pending: pending.promise })
  await router.push('/admin/reports/equipment?line=Cutter01')
  await vi.waitFor(() => expect(reads).toHaveLength(2))
  const release = registerDeviceSwitchGuard('equipment-report', async () => false)
  await router.replace({ query: { line: 'Cutter02' } })
  expect(deviceSelection.id).toBe('Cutter01')
  expect(reads[0].signal?.aborted).toBe(false)
  release()
  await router.replace({ query: { line: 'Cutter02' } })
  expect(deviceSelection.id).toBe('Cutter02')
  expect(reads.every(read => read.signal?.aborted)).toBe(true)
  pending.resolve(respond({}))
  await flushPromises()
  expect(reads.map(read => read.url.pathname)).toEqual(['/api/v1/energy-report/day', '/api/v1/energy-report/tasks'])
})

test('工人登录后只预热我的任务，退出清除设备和路由筛选', async () => {
  const reads = serveReports({ signedIn: false })
  await router.push('/login')
  await completeAuthentication({ ...admin, user_id: 'worker-1', role: 'worker' })
  await router.replace('/worker/tasks?start=2026-11-01&end=2026-11-01&page=2')
  await vi.waitFor(() => expect(reads).toHaveLength(1))
  expect(reads[0].url.pathname).toBe('/api/v1/workshop/tasks')
  expect(Object.fromEntries(reads[0].url.searchParams)).toMatchObject({
    device_id: 'Cutter01', report_date: '2026-11-01', page: '2', sort_mode: 'worker', warmup: 'true',
  })
  registerDeviceSwitchQuery('worker-tasks', () => ({ page: '2' }))
  expect(deviceSwitchQuery('worker-tasks')).toEqual({ page: '2' })
  expect(sessionStorage.getItem('cutting-report.device-id')).toBe('Cutter01')
  await logout()
  expect(deviceSwitchQuery('worker-tasks')).toBeUndefined()
  expect(sessionStorage.getItem('cutting-report.device-id')).toBeNull()
  expect(deviceSelection).toMatchObject({ id: '', items: [], ready: false, loading: false, error: '' })
})

test('型材报表首屏按每页 10 条预热目标产线的明细，保留页码', async () => {
  const reads = serveReports()
  await router.push('/admin/profile-cutting/reports?page=3')
  await vi.waitFor(() => expect(reads).toHaveLength(1))
  await flushPromises()
  expect(reads.map(read => read.url.pathname)).toEqual(['/api/v1/profile-cutting/report'])
  expect(reads.every(read => read.line === 'Profile01')).toBe(true)
  expect(Object.fromEntries(reads[0].url.searchParams)).toMatchObject({ page: '3', page_size: '10' })
})

test.each(['active', 'completed', 'exception'])('旧状态链接 %s 回到全部完工明细第一页，保留指定日期', async status => {
  const reads = serveReports()
  await router.push('/admin/profile-cutting/reports?start=2026-10-10&end=2026-10-10&task_status=' + status + '&page=3')
  await vi.waitFor(() => expect(reads).toHaveLength(1))
  expect(Object.fromEntries(reads[0].url.searchParams)).toEqual({ start: '2026-10-10', end: '2026-10-10', page: '1', page_size: '10' })
})

test.each([
  { path: '/admin/cutting/home', count: 1 },
  { path: '/admin/reports/leadership', count: 2 },
])('切割概览只读当月，领导报表额外读取链接中的区间 $path', async ({ path, count }) => {
  const reads = serveReports()
  await router.push(path + '?start=2026-11-01&end=2026-11-20')
  await vi.waitFor(() => expect(reads).toHaveLength(count))
  for (const { url, line } of reads) {
    expect(url.pathname).toBe('/api/v1/leadership-report')
    expect(line).toBe('Cutter01')
    expect(url.searchParams.get('device_id')).toBe('Cutter01')
  }
  expect(reads[0].url.searchParams.get('report_month')).toMatch(/^\d{4}-\d{2}$/)
  if (count === 2) {
    expect(Object.fromEntries(reads[1].url.searchParams)).toMatchObject({ start_date: '2026-11-01', end_date: '2026-11-20' })
  }
})

test('退出失败保留用户、目录与当前页面，重试成功后再清理', async () => {
  serveReports()
  await router.push('/admin/home')
  await flushPromises()
  vi.mocked(fetch).mockResolvedValueOnce(new Response('gateway error', { status: 502 }))
  await logout()
  expect(router.currentRoute.value.name).toBe('admin-home')
  expect(session.user).toEqual(admin)
  expect(deviceSelection.items).toEqual(lines)
  await logout()
  expect(router.currentRoute.value.name).toBe('login')
  expect(session.user).toBeNull()
  expect(deviceSelection.ready).toBe(false)
})

test.each([true, false])('并发刷新合并为一次后续请求，完整目录要求为 %s', async (includeLines) => {
  const pending = deferred<Response>()
  const reads = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce(respond({ default_device_id: 'Cutter02', items: lines.slice(1) }))
  const initial = loadDevices()
  const upgrade = loadDevices({ includeLines, force: !includeLines })
  const duplicate = loadDevices({ includeLines, force: !includeLines })
  pending.resolve(respond({ default_device_id: 'Cutter01', items: lines.slice(0, 1) }))
  await Promise.all([initial, upgrade, duplicate])
  expect(reads.mock.calls.map(([url]) => url)).toEqual([
    '/api/v1/devices', includeLines ? '/api/v1/production-lines' : '/api/v1/devices',
  ])
  expect(deviceSelection.items).toEqual(lines.slice(1))
  expect(deviceSelection.id).toBe('Cutter02')
})

test('过期会话不再补发已排队的完整目录请求', async () => {
  const pending = deferred<Response>()
  const reads = vi.spyOn(globalThis, 'fetch').mockReturnValue(pending.promise)
  const initial = loadDevices()
  const upgrade = loadDevices({ includeLines: true })
  await flushPromises()
  expireSession()
  pending.resolve(respond({ default_device_id: 'Cutter01', items: lines }))
  await Promise.all([initial, upgrade])
  expect(reads.mock.calls.map(([url]) => url).filter(url => String(url).includes('production-lines'))).toEqual([])
  expect(deviceSelection.ready).toBe(false)
})

test('退出时收到会话过期响应只提交一次退出请求', async () => {
  serveReports()
  await router.push('/admin/home')
  await flushPromises()
  const requests = vi.mocked(fetch)
  requests.mockResolvedValueOnce(new Response(null, { status: 401, headers: { 'X-Session-Expired': '1' } }))
  await logout()
  expect(router.currentRoute.value.name).toBe('login')
  expect(requests.mock.calls.filter(([url]) => url === '/api/v1/auth/logout')).toHaveLength(1)
  expect(session.user).toBeNull()
  expect(deviceSelection.ready).toBe(false)
})

test('受限账号直达未授权地址时仅打开已授权报表，全部切割设备共享权限', async () => {
  const reads = serveReports()
  setMemberSession('automation', 'workshop-report')
  await router.push('/admin/settings/admins')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('workshop-report')
  expect(router.currentRoute.value.query.line).toBe('Cutter01')
  const navigation = useRouteStore(createPinia())
  expect(navigation.primaryMenus.map(item => item.key)).toEqual(['automation'])
  expect(navigation.settingsMenu).toBeUndefined()
  expect(navigation.navigationLines.map(line => line.id)).toEqual(['Cutter01', 'Cutter02'])
  expect(navigation.secondaryMenus.flatMap(menu => menu.children?.map(child => child.key) ?? []))
    .toEqual(['workshop-report'])
  expect(navigation.searchMenus.some(menu => menu.routePath.includes('leadership'))).toBe(false)
  await router.push('/admin/reports/workshop?line=Cutter02')
  expect(deviceSelection.id).toBe('Cutter02')
  await router.push('/worker/tasks')
  expect(router.currentRoute.value.name).toBe('workshop-report')
  expect(reads).toHaveLength(0)
})
