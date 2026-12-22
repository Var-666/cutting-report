import { expect, test } from '@playwright/test'
import { login } from './session-fixture'

test('批量派发逐键输入及替换两位小数板厚，提交值与输入一致', async ({ page }) => {
  const machine = '192.0.2.10'
  await page.route('**/api/v1/cutting/status?*', async route => {
    const response = await route.fetch()
    const json = await response.json()
    json.data.can_push = true
    json.data.magic_box.configured = true
    json.data.magic_box.machine_ips = [machine]
    await route.fulfill({ response, json })
  })
  await page.route('**/api/v1/cutting/machines', route => route.fulfill({
    json: { success: true, data: { items: [{ machine_ip: machine, configured: true, online: true }] } },
  }))
  const batch = '**/api/v1/cutting/dispatches/batch'
  await page.route(batch, route => route.fulfill({ status: 503, json: { detail: '测试拦截派发' } }))
  await login(page, '/admin/cutting-dispatch?line=Cutter01&project_id=PRJ-MOCK-002&catalog_id=CAT-MOCK-2')
  await page.getByRole('button', { name: '派发 failed-sample.GEN' }).click()
  const thickness = page.getByRole('spinbutton', { name: 'failed-sample.GEN 板厚' })
  const submit = page.getByRole('button', { name: /^确认派发 [01] 个文件$/ })
  const quantity = page.getByRole('spinbutton', { name: 'failed-sample.GEN 数量' })
  for (const [field, invalid] of [[thickness, '12.35e'], [quantity, '2e']] as const) {
    await field.selectText()
    await field.pressSequentially(invalid)
    await expect(submit).toBeDisabled()
    await field.press('Tab')
    await expect(submit).toBeDisabled()
    await field.selectText()
    await field.pressSequentially('1')
    await field.clear()
    await expect(submit).toBeEnabled()
  }
  for (const value of ['0.05', '999.99', '12.35']) {
    await thickness.selectText()
    await thickness.pressSequentially(value)
    await thickness.press('Tab')
    await expect(thickness).toHaveValue(value)
  }
  const request = page.waitForRequest(batch)
  await page.getByRole('button', { name: '确认派发 1 个文件' }).click()
  expect((await request).postDataJSON()).toMatchObject({
    machine_ip: machine, items: [{ document_id: 'DOC-MOCK-FAILED', thickness: 12.35, quantity: 1 }],
  })
})

test('文件派发按船号和项目名称连续检索，确认选择后才切换目录', async ({ page }) => {
  await login(page, '/admin/cutting-dispatch?line=Cutter01')
  const search = page.getByRole('combobox', { name: '搜索并选择支持项目' })
  const tree = page.getByRole('tree', { name: 'PDM项目目录' })
  const options = page.getByRole('option')
  await expect(tree.getByText('船体专业')).toBeVisible()

  await search.click()
  await search.pressSequentially('cmyz0188')
  await expect(search).toHaveValue('cmyz0188')
  await expect(options).toHaveText(['文件派发模拟项目 · CMYZ0188'])
  await expect(tree.getByText('船体专业')).toBeVisible()
  await search.press('Enter')
  await expect(tree.getByText('模拟文件组')).toBeVisible()
  await expect(search).toHaveValue('')

  await search.click()
  await expect(options).toHaveCount(2)
  await search.fill('不存在的船号')
  await expect(page.getByText('没有匹配的支持项目')).toBeVisible()
  await search.clear()
  await expect(options).toHaveCount(2)
  await search.fill('联调')
  await expect(options).toHaveText(['扬州切割联调项目 · CMYZ0177'])
  await options.click()
  await expect(tree.getByText('船体专业')).toBeVisible()
  await expect(search).toHaveValue('')
})

test('车间日期草稿只在应用后生效，导出请求使用当前产线、区间和图表类型', async ({ page }) => {
  await login(page, '/admin/reports/workshop?start=2026-08-18&end=2026-08-18&line=Cutter01')
  await expect(page.getByRole('row').filter({ hasText: 'OP-027' })).toBeVisible()
  const picker = page.getByRole('button', { name: /统计区间/ })
  await picker.click()
  const period = page.getByRole('dialog', { name: '选择报表统计区间' })
  await period.getByRole('button', { name: /2026年8月30日/ }).click()
  await period.getByRole('button', { name: /2026年9月1日/ }).press('Enter')
  await expect(period).toContainText('共 3 天')
  await page.keyboard.press('Escape')
  await expect(picker).toBeFocused()
  await expect(picker).toContainText('2026年08月18日')
  await picker.click()
  const day = period.getByRole('button', { name: /2026年8月17日/ })
  await expect(day).toBeVisible()
  await day.click()
  await expect(period).toContainText('2026年08月17日')
  await period.getByRole('button', { name: /2026年8月18日/ }).click()
  await expect(period).toContainText('共 2 天')
  expect(new URL(page.url()).searchParams.get('start')).toBe('2026-08-18')
  const loaded = page.waitForResponse(response => {
    const url = new URL(response.url())
    return url.pathname === '/api/v1/workshop/range' && url.searchParams.get('start_date') === '2026-08-17'
  })
  await period.getByRole('button', { name: '应用' }).click()
  expect((await loaded).ok()).toBe(true)
  await expect(page).toHaveURL(url => url.searchParams.get('start') === '2026-08-17')
  const exportMenu = page.getByRole('button', { name: '导出报表', exact: true })
  await expect(exportMenu).toHaveCount(1)
  await expect(exportMenu).toHaveAttribute('aria-haspopup', 'menu')
  await page.getByRole('combobox', { name: '导出图表类型' }).click()
  await page.getByRole('option', { name: '折线图' }).click()
  const accepted = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/v1/reports' && response.request().method() === 'POST')
  await exportMenu.click()
  await page.getByRole('menuitem', { name: '导出 HTML' }).click()
  const response = await accepted
  expect(response.ok()).toBe(true)
  expect(await response.request().headerValue('X-Production-Line')).toBe('Cutter01')
  expect(response.request().postDataJSON()).toMatchObject({
    report_type: 'workshop', period_start: '2026-08-17', period_end: '2026-08-18', parameters: { chart_type: 'line' },
  })
})

test('定时任务保护未保存的草稿，保存停用任务后刷新可读回时间和收件人', async ({ page }) => {
  await login(page, '/admin/automation')
  await page.getByRole('button', { name: '新建任务' }).click()
  const sheet = page.getByRole('dialog', { name: '新建定时任务' })
  const name = '隔离测试周报'
  await sheet.getByRole('textbox', { name: '任务名称' }).fill(name)
  await sheet.getByRole('combobox', { name: '执行频率' }).click()
  await page.getByRole('option', { name: '每周' }).click()
  await expect(sheet.getByRole('combobox', { name: '星期' })).toBeVisible()
  await sheet.locator('input[name="run_time"]').fill('16:15')
  const attempts = sheet.getByRole('spinbutton', { name: '最大尝试次数' })
  await sheet.getByText('最大尝试次数', { exact: true }).click()
  await expect(attempts).toBeFocused()
  await attempts.fill('4')
  await attempts.press('ArrowUp')
  await expect(attempts).toHaveValue('5')
  await sheet.getByRole('checkbox', { name: '启用定时任务' }).click()
  await sheet.getByRole('button', { name: '取消', exact: true }).click()
  await page.getByRole('button', { name: '继续编辑' }).click()
  await expect(sheet.getByRole('textbox', { name: '任务名称' })).toHaveValue(name)
  await expect(sheet.getByRole('checkbox', { name: '启用定时任务' })).not.toBeChecked()
  await sheet.getByRole('button', { name: '添加邮箱' }).click()
  const email = sheet.getByRole('textbox', { name: '收件人邮箱' })
  await email.fill('bad-address')
  await email.press('Enter')
  await expect(sheet.getByText('请输入有效的邮箱地址')).toBeVisible()
  await email.fill(Array.from({ length: 21 }, (_, i) => i + '@example.invalid').join(';'))
  await sheet.getByRole('button', { name: '添加', exact: true }).click()
  await expect(sheet.getByText('最多添加 20 个收件人')).toBeVisible()
  await email.fill('<Weekly@example.invalid>；weekly@example.invalid,other@example.invalid')
  await email.press('Enter')
  await expect(sheet.getByText('weekly@example.invalid', { exact: true })).toHaveCount(1)
  await sheet.getByRole('button', { name: '移除 other@example.invalid' }).click()
  await expect(sheet.getByText('other@example.invalid', { exact: true })).toHaveCount(0)
  await sheet.getByRole('button', { name: '创建任务' }).click()
  const card = page.getByRole('article', { name })
  await expect(card).toBeVisible()
  await page.reload()
  const enabled = card.getByRole('switch', { name: '启用：' + name })
  await expect(enabled).toBeVisible()
  await expect(enabled).not.toBeChecked()
  await card.getByRole('button', { name: '更多操作：' + name }).click()
  await page.getByRole('menuitem', { name: '编辑设置' }).click()
  const editor = page.getByRole('dialog', { name: '编辑定时任务' })
  await expect(editor.getByRole('combobox', { name: '执行频率' })).toContainText('每周')
  await expect(editor.locator('input[name="run_time"]')).toHaveValue('16:15')
  await expect(editor.getByRole('spinbutton', { name: '最大尝试次数' })).toHaveValue('5')
  await expect(editor.getByText('weekly@example.invalid', { exact: true })).toBeVisible()
})
