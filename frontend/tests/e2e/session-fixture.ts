import { expect, type Page } from '@playwright/test'

export async function login(page: Page, target: string) {
  await page.goto(target)
  const destination = new URL(target, page.url())
  await page.locator('input[name="username"]').fill('browser-admin')
  await page.locator('input[name="password"]').fill('local-only-operator')
  await page.locator('button[type="submit"]').click()
  await expect(page).toHaveURL(url => url.pathname === destination.pathname)
}
