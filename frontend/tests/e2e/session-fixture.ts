import { expect, type Page } from '@playwright/test'

export async function login(page: Page, target: string) {
  await page.goto(target)
  await page.locator('input[name="username"]').fill('browser-admin')
  await page.locator('input[name="password"]').fill('browser-test-only')
  const response = page.waitForResponse(result => new URL(result.url()).pathname === '/api/v1/auth/login')
  await page.locator('button[type="submit"]').click()
  expect((await response).status()).toBe(200)
  await expect(page).toHaveURL(url => url.pathname === new URL(target, url).pathname)
}
