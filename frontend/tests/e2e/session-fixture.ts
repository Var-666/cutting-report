import { expect, type Page } from '@playwright/test'

export async function login(page: Page, target: string, username = 'browser-admin') {
  await page.goto(target)
  const destination = new URL(target, page.url())
  await page.locator('input[name="username"]').fill(username)
  await page.locator('input[name="password"]').fill('local-only-operator')
  await page.locator('button[type="submit"]').click()
  await expect(page).toHaveURL(url => url.pathname === destination.pathname)
}

export async function simulateOnlineMachine(page: Page) {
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
  return machine
}
