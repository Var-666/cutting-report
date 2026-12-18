import { expect, test, type Page } from '@playwright/test'
import { login } from './session-fixture'

function alarmsResponse(page: Page, status: string | null) {
  return page.waitForResponse(response => {
    const url = new URL(response.url())
    return response.request().method() === 'GET' && url.pathname === '/api/v1/alarm-center'
      && url.searchParams.get('status') === status
  })
}

test('alarm center filters persisted incidents to open events', async ({ page }) => {
  const initial = alarmsResponse(page, null)
  await login(page, '/admin/alarms?line=Cutter01')
  expect((await initial).status()).toBe(200)

  const alarms = page.getByRole('group', { name: '切割机告警事件' })
  const open = alarms.getByRole('row').filter({ hasText: 'E2E-OPEN' })
  const closed = alarms.getByRole('row').filter({ hasText: 'E2E-CLOSED' })
  await expect(open).toBeVisible()
  await expect(closed).toBeVisible()
  await expect(closed).toContainText('1 分钟')

  const filter = page.getByRole('button', { name: '当前异常（1）', exact: true })
  const [filtered] = await Promise.all([alarmsResponse(page, 'open'), filter.click()])
  expect(filtered.status()).toBe(200)
  await expect(filter).toHaveAttribute('aria-pressed', 'true')
  await expect(open).toBeVisible()
  await expect(closed).toHaveCount(0)
})
