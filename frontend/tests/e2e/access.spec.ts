import { expect, test, type APIRequestContext } from '@playwright/test'
import { simulateOnlineMachine } from './session-fixture'

const auth = '/api/v1/auth'

async function createMember(request: APIRequestContext, username: string, name: string, permissions: string[]) {
  const password = 'local-only-operator'
  const credentials = { username, password }
  const admin = await request.post(auth + '/login', { data: { username: 'browser-admin', password } })
  expect(admin.ok()).toBe(true)
  const account = await request.post(auth + '/users', { data: { ...credentials, display_name: '测试业务成员' } })
  expect(account.status()).toBe(201)
  const userId = (await account.json()).data.user_id
  const created = await request.post(auth + '/access/roles', {
    data: { name, permissions },
  })
  expect(created.status()).toBe(201)
  const role = (await created.json()).data
  const assignment = { user_id: userId }
  expect((await request.put(auth + '/access/assignment', {
    data: { ...assignment, expected_role_id: null, role_id: role.role_id, revision: role.revision },
  })).ok()).toBe(true)
  return { credentials, assignment, role }
}

test('仅有型材切割权限且未配置数据源时切回默认型材产线，显示未连接提示且不查询报表或提供配置入口', async ({ page, request }) => {
  const { credentials } = await createMember(request, 'profile-reader', '型材报表查看', ['profile-cutting-report'])
  const login = await page.request.post(auth + '/login', { data: credentials })
  expect(login.ok()).toBe(true)
  const reports: string[] = []
  page.on('request', req => {
    const path = new URL(req.url()).pathname
    if (path.startsWith('/api/v1/profile-cutting/')) reports.push(path)
  })
  await page.goto('/admin/profile-cutting/reports?line=Cutter01')
  await expect(page).toHaveURL('/admin/profile-cutting/reports?line=profile-cutting')
  const main = page.locator('#admin-main')
  await expect(main.getByText('型材切割数据源未连接')).toBeVisible()
  await expect(main.getByText('请联系管理员接入数据源后再查看。')).toBeVisible()
  await expect(main.getByText('数据库配置')).toHaveCount(0)
  expect(reports).toEqual([])
})

test('按页面开放派发与计划管理，保留管理设置限制，撤权后旧会话失效', async ({ page, request }) => {
  const { credentials, assignment, role } = await createMember(
    request, 'audit-reader', '推送与文件派发', ['automation', 'cutting-dispatch'],
  )

  const denied: string[] = []
  page.on('response', response => {
    if (response.status() === 403) denied.push(response.url())
  })
  await simulateOnlineMachine(page)
  await page.goto('/admin/settings/admins')
  await page.locator('input[name="username"]').fill(credentials.username)
  await page.locator('input[name="password"]').fill(credentials.password)
  await page.locator('button[type="submit"]').click()
  await expect(page).toHaveURL(/\/admin\/cutting-dispatch/)
  await page.goto('/admin/cutting-dispatch?line=Cutter01&project_id=PRJ-MOCK-002&catalog_id=CAT-MOCK-2')
  await expect(page.locator('.dispatch-history-panel')).toBeVisible()
  await page.getByRole('button', { name: '派发 failed-sample.GEN' }).click()
  await expect(page.getByRole('spinbutton', { name: 'failed-sample.GEN 板厚' })).toBeVisible()
  await page.keyboard.press('Escape')
  const schedules = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/automation/schedules')
  await page.goto('/admin/automation')
  expect((await schedules).status()).toBe(200)
  await expect(page.getByRole('button', { name: '新建任务' })).toBeEnabled()
  await expect(page.locator('[data-slot="shortcut"]')).toHaveCount(0)
  await expect(page.locator('a[href^="/admin/settings"]')).toHaveCount(0)
  expect(denied).toEqual([])

  expect((await request.put(auth + '/access/assignment', {
    data: { ...assignment, expected_role_id: role.role_id, role_id: null },
  })).ok()).toBe(true)
  await page.reload()
  await expect(page.locator('input[name="username"]')).toBeVisible()
})
