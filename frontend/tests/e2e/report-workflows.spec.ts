import { expect, test, type Page } from '@playwright/test'
import { login } from './session-fixture'

const day = '2026-08-18'
const period = `start=${day}&end=${day}`

function periodResponse(page: Page, path: string, line: string, dateKey: 'start_date' | 'start') {
  return page.waitForResponse(response => {
    const request = response.request()
    const url = new URL(response.url())
    const endKey = dateKey === 'start_date' ? 'end_date' : 'end'
    return request.method() === 'GET' && request.headers()['x-production-line'] === line
      && url.pathname === path && url.searchParams.get(dateKey) === day && url.searchParams.get(endKey) === day
  })
}

test('leadership report displays the selected production day and task count', async ({ page }) => {
  const response = periodResponse(page, '/api/v1/leadership-report', 'Cutter01', 'start_date')
  await login(page, `/admin/reports/leadership?${period}&line=Cutter01`)
  expect((await response).status()).toBe(200)

  const table = page.getByRole('region', { name: '区间每日明细与趋势' }).getByRole('table')
  const row = table.getByRole('row').filter({
    has: page.getByRole('cell', { name: '2026年08月18日', exact: true }),
  })
  await expect(row.getByRole('cell', { name: '14', exact: true })).toBeVisible()
})

test('energy report displays tasks for the selected production day', async ({ page }) => {
  const response = periodResponse(page, '/api/v1/energy-report/range', 'Cutter01', 'start_date')
  await login(page, `/admin/reports/equipment?${period}&line=Cutter01`)
  expect((await response).status()).toBe(200)

  const tasks = page.getByRole('group', { name: '任务能耗明细表' })
  const projectRows = tasks.getByRole('row').filter({
    has: page.getByRole('cell', { name: 'A001', exact: true }),
  })
  await expect(projectRows).toHaveCount(7)
})

test('welding report opens jobs for the selected workpiece', async ({ page }) => {
  const serial = 'BROWSER-WELD-001'
  const response = periodResponse(page, '/api/v1/welding/workpieces', 'welding', 'start')
  await login(page, `/admin/welding/reports?${period}&line=welding`)
  expect((await response).status()).toBe(200)

  const row = page.getByRole('row').filter({ has: page.getByRole('cell', { name: serial, exact: true }) })
  await expect(row.getByRole('cell', { name: 'BROWSER-WELD', exact: true })).toBeVisible()
  const [details] = await Promise.all([
    page.waitForResponse(result => {
      const url = new URL(result.url())
      return url.pathname === '/api/v1/welding/workpieces/jobs'
        && (url.searchParams.get('workpiece_serial') || url.searchParams.get('serial_number')) === serial
    }),
    row.press('Enter'),
  ])
  expect(details.status()).toBe(200)
  await expect(page.getByLabel('工件焊接作业', { exact: true })
    .getByRole('cell', { name: serial, exact: true })).toBeVisible()
})
