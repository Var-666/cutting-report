import { expect, test, type Page } from '@playwright/test'
import { open } from 'node:fs/promises'

async function login(page: Page, target: string) {
  await page.goto(target)
  await page.locator('input[name="username"]').fill('browser-admin')
  await page.locator('input[name="password"]').fill('browser-test-only')
  const response = page.waitForResponse(result => new URL(result.url()).pathname === '/api/v1/auth/login')
  await page.locator('button[type="submit"]').click()
  expect((await response).status()).toBe(200)
  await expect(page).toHaveURL(url => url.pathname === new URL(target, url).pathname)
}

test('password login establishes a session across a page reload', async ({ page }) => {
  await login(page, '/admin/home')
  await page.reload()
  await expect(page).toHaveURL(/\/admin\/home$/)
  const response = await page.request.get('/api/v1/auth/status')
  const session = (await response.json()).data
  expect(session.authenticated).toBe(true)
  expect(session.user.role).toBe('admin')
})

test('workshop report queries an explicit day and displays its production rows', async ({ page }) => {
  const response = page.waitForResponse(result => {
    const url = new URL(result.url())
    return url.pathname === '/api/v1/workshop/range' && url.searchParams.get('start_date') === '2026-08-18'
  })
  await login(page, '/admin/reports/workshop?start=2026-08-18&end=2026-08-18')
  expect((await response).status()).toBe(200)
  await expect(page.getByRole('table').getByRole('row').filter({ hasText: 'OP-027' })).toHaveCount(1)
})

test('report history downloads a rendered PDF', async ({ page }) => {
  await login(page, '/admin/reports/center')
  const pdf = page.getByRole('button', { name: '下载 PDF', exact: true })
  await expect(pdf).toHaveCount(1)
  const [download] = await Promise.all([page.waitForEvent('download'), pdf.click()])
  expect(download.suggestedFilename()).toBe('browser-report.pdf')
  const file = await open(await download.path())
  try {
    const magic = Buffer.alloc(5)
    await file.read(magic)
    expect(magic.toString()).toBe('%PDF-')
  } finally {
    await file.close()
  }
})

test('file dispatch persists a successful assignment to a configured machine', async ({ page }) => {
  const document = 'Z806C080A001.GEN'
  await login(page, '/admin/cutting-dispatch')
  await page.getByRole('button', { name: /Browser fixture project/ }).last().click()
  await page.getByRole('button', { name: 'Browser fixture directory', exact: true }).click()
  await page.getByRole('button', { name: `派发 ${document}`, exact: true }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('combobox', { name: '目标机床' }).click()
  await page.getByRole('option', { name: /192\.0\.2\.10/ }).click()
  const executed = page.waitForResponse(result => result.request().method() === 'POST'
    && /\/api\/v1\/cutting\/dispatches\/[^/]+\/execute$/.test(new URL(result.url()).pathname))
  await dialog.getByRole('button', { name: '确认派发', exact: true }).click()
  const response = await executed
  expect(response.status()).toBe(200)
  const dispatch = (await response.json()).data
  expect(dispatch.status).toBe('sent')
  await dialog.getByRole('button', { name: '完成', exact: true }).click()
  await expect(dialog).toBeHidden()
  await page.reload()
  const saved = await page.request.get(`/api/v1/cutting/dispatches/${dispatch.dispatch_id}`)
  expect((await saved.json()).data.status).toBe('sent')
})
