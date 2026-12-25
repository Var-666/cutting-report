import { expect, test } from '@playwright/test'
import { login } from './session-fixture'

const period = 'start=2026-08-18&end=2026-08-18'

test('刷新保留车间区间和机床，退出后原链接不能再读取任务', async ({ page }) => {
  const target = '/admin/reports/workshop?' + period + '&line=Cutter01'
  await login(page, target)
  const task = page.getByRole('row').filter({ hasText: 'OP-027' })
  await expect(task).toBeVisible()
  await page.reload()
  await expect(task).toBeVisible()
  const query = new URL(page.url()).searchParams
  expect([query.get('line'), query.get('start'), query.get('end')])
    .toEqual(['Cutter01', '2026-08-18', '2026-08-18'])

  const account = page.getByRole('button', { name: /^账号菜单/ })
  const logout = page.getByRole('menuitem', { name: '退出登录' })
  await account.click()
  await expect(logout).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(account).toBeFocused()
  await page.getByRole('button', { name: '展开或收起主导航' }).click()
  await account.click()
  await logout.click()
  await expect(page.locator('input[name="username"]')).toBeVisible()
  await page.goto(target)
  await expect(page.locator('input[name="username"]')).toBeVisible()
  await expect(task).toHaveCount(0)
})

test('焊接稼动率和等待时间只计采样前作业，按工件下钻保留两条独立作业', async ({ page }) => {
  const waitResponse = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/welding/statistics/daily-wait')
  await login(page, '/admin/welding/reports?' + period + '&line=welding')
  const response = await waitResponse
  expect(response.status()).toBe(200)
  expect((await response.json()).data).toMatchObject({
    production_date: '2026-08-18',
    rows: [{ device_no: 0, data_as_of: '2026-08-18T12:00:00+08:00', power_on_hours: 2,
      welding_hours: 0.5, waiting_hours: 1.5, utilization: 25 }],
    summary: { valid_device_count: 1, utilization: 25, waiting_hours: 1.5 },
  })
  const waiting = page.getByLabel('当日稼动率与等待', { exact: true })
  await expect(waiting).toContainText('产线稼动率25.0%')
  await expect(waiting).toContainText('1/2 台有效 · 总等待 1.50 h')
  const first = waiting.getByRole('group', { name: '设备 0' })
  await expect(first).toHaveAttribute('title', /截至 12:00/)
  await expect(first).toContainText('25.0%')
  await expect(waiting.getByRole('group', { name: '设备 1' })).toContainText('待核实')
  const serial = page.getByRole('cell', { name: 'BROWSER-WELD-001', exact: true })
  const row = page.getByRole('row').filter({ has: serial })
  await expect(row.getByRole('cell', { name: '4.0', exact: true })).toBeVisible()
  await expect(row).toContainText('0.75')
  await row.press('Enter')
  const jobs = page.getByLabel('工件焊接作业', { exact: true })
  await expect(jobs.getByRole('row').filter({ has: serial })).toHaveCount(2)
  await expect(jobs).toContainText('2.50')
  await expect(jobs).toContainText('1.50')
})

test('只看当前异常时排除已经解除的告警', async ({ page }) => {
  await login(page, '/admin/alarms?line=Cutter01')
  const rows = page.getByRole('group', { name: '切割机告警事件' }).getByRole('listitem').getByRole('button')
  const resolved = rows.filter({ hasText: 'E2E-CLOSED' })
  await expect(resolved).toBeVisible()
  await page.getByRole('button', { name: '当前异常（1）' }).click()
  await expect(resolved).toHaveCount(0)
  await expect(rows.filter({ hasText: 'E2E-OPEN' })).toBeVisible()
})

test('车间更正取消不写入，冲突保留原因，连点只提交一次并在成功后刷新归属', async ({ page }) => {
  let confirmed = true
  let taskId = ''
  const writes: { path: string; device: string | null; body: unknown }[] = []
  await page.route('**/api/v1/workshop/range?*', async route => {
    const response = await route.fetch()
    const json = await response.json()
    const row = json.data?.items?.find((item: { program_no: string }) => item.program_no === 'OP-027')
    if (row) {
      taskId = row.task_id
      row.confirmed_by = confirmed ? '张三' : null
      row.confirmed_by_id = confirmed ? 'worker-1' : null
    }
    await route.fulfill({ response, json })
  })
  await page.route('**/api/v1/workshop/tasks/*/correct*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    writes.push({ path: url.pathname, device: url.searchParams.get('device_id'), body: request.postDataJSON() })
    if (writes.length === 1) {
      await route.fulfill({ status: 409, json: { detail: '任务归属已变化' } })
    } else {
      confirmed = false
      await route.fulfill({ json: { success: true, data: {} } })
    }
  })
  await login(page, '/admin/reports/workshop?' + period + '&line=Cutter01')
  const task = page.getByRole('row').filter({ hasText: 'OP-027' })
  const correct = task.getByRole('button', { name: '更正' })
  await correct.click()
  const dialog = page.getByRole('dialog', { name: '更正确认' })
  await expect(dialog).toContainText('张三')
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toBeHidden()
  expect(writes).toHaveLength(0)

  await correct.click()
  const reason = '原确认人选择错误'
  await dialog.getByRole('button', { name: reason }).click()
  const submit = dialog.getByRole('button', { name: '撤销任务确认' })
  await submit.dblclick()
  await expect(dialog.getByRole('alert')).toContainText('任务归属已变化')
  await expect(dialog.getByRole('textbox')).toHaveValue(reason)
  const expected = {
    path: '/api/v1/workshop/tasks/' + encodeURIComponent(taskId) + '/correct', device: 'Cutter01',
    body: { action: 'revoke', worker_id: null, reason, report_date: '2026-08-18' },
  }
  expect(writes).toEqual([expected])
  await submit.click()
  await expect(dialog).toBeHidden()
  await expect(task).toContainText('待确认')
  await expect(correct).toHaveCount(0)
  expect(writes).toEqual([expected, expected])
})
