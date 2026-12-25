import { expect, test, type Locator } from '@playwright/test'
import { login, simulateOnlineMachine } from './session-fixture'

test('CSS资料目录收放保留项目，项目溢出列表支持键盘进入、顺序移动和 Esc 返回触发按钮', async ({ page }) => {
  const projects = Array.from({ length: 12 }, (_, i) => ({ value: String(i), label: '项目名称与船号 CMYZ00' + i }))
  await page.route('**/api/v1/pdm-statistics/options*', route => route.fulfill({
    json: { success: true, data: { projects, types: [], professions: [], responsible_people: [] } },
  }))
  await page.route('**/api/v1/pdm-statistics/report*', route => route.fulfill({
    json: { success: true, data: { tables: [], group_by: 'project', summaries: {}, start_date: '2026-08-01', end_date: '2026-08-18' } },
  }))
  await login(page, '/admin/pdm-statistics?' + projects.map(p => 'project=' + p.value).join('&'))
  const directory = page.getByRole('navigation', { name: 'CSS资料统计导航' })
  await expect(directory.getByRole('button', { name: '项目', exact: true })).toHaveAttribute('aria-expanded', 'true')
  await page.getByRole('button', { name: '取消固定菜单' }).click()
  await page.mouse.move(800, 300)
  await expect(directory).toBeHidden()
  const pin = page.getByRole('button', { name: '固定菜单', exact: true })
  await pin.hover()
  await expect(directory).toBeVisible()
  await pin.click()
  await directory.getByRole('link', { name: '详设图纸' }).click()
  await expect(page).toHaveURL(url => url.searchParams.get('type') === '详设图纸')
  expect(new URL(page.url()).searchParams.getAll('project')).toEqual(projects.map(p => p.value))
  const projectDialog = page.getByRole('dialog').filter({ has: page.getByRole('heading', { name: '选择项目', exact: true }) })
  await expect(projectDialog.getByRole('group', { name: '已选项目' }).getByRole('button', { pressed: true })).toHaveCount(projects.length)
  await projectDialog.getByRole('button', { name: '确认', exact: true }).click()
  await expect(projectDialog).toBeHidden()
  const trigger = page.getByRole('button', { name: /^另有 \d+ 个项目$/ })
  await trigger.press('Enter')
  const remove = page.getByRole('dialog').getByRole('button', { name: /^移除项目/ })
  await expect(remove.first()).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(remove.nth(1)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await expect(remove).toHaveCount(0)
  await directory.getByRole('button', { name: '专业', exact: true }).click()
  await directory.getByRole('button', { name: '工法', exact: true }).click()
  await directory.getByRole('list', { name: '工法资料类型' }).getByRole('link', { name: '设备资料' }).click()
  await expect(page.getByText('当前项目或专业没有对应资料')).toBeVisible()
  await expect(directory.locator('a[aria-current="page"]')).toHaveText(['设备资料'])
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
})

async function checkColumns(group: Locator) {
  const scroller = group.locator('[data-slot="table-container"]')
  await scroller.evaluate(el => { el.scrollLeft = el.scrollWidth })
  const measurements = await scroller.evaluate(el => {
    const bounds = el.getBoundingClientRect()
    const tableWidth = el.querySelector('table')!.getBoundingClientRect().width
    // Stable columns stop growing at their caps. Only the excess space is split between the margins.
    const margin = Math.max(0, (el.clientWidth - tableWidth) / 2)
    const left = bounds.left + el.clientLeft + margin
    const right = bounds.left + el.clientLeft + el.clientWidth - margin
    const first = el.querySelector('tbody tr')!
    const check = first.querySelector('[data-fixed="left"]')!.getBoundingClientRect()
    const action = first.querySelector('[data-fixed="right"]')!.getBoundingClientRect()
    const button = first.querySelector('button:not([role="checkbox"])')!.getBoundingClientRect()
    return {
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      aligned: Math.abs(action.right - right) <= 1 && Math.abs(check.left - left) <= 1,
      usable: check.right < action.left && button.left >= action.left && button.right <= action.right + 1,
    }
  })
  expect(measurements).toEqual({ overflow: 0, aligned: true, usable: true })
}

test('派发在桌面宽度、两种侧栏状态和缩放后的可用宽度下保留固定列和操作', async ({ page }) => {
  await simulateOnlineMachine(page)
  await login(page, '/admin/cutting-dispatch?line=Cutter01&project_id=PRJ-MOCK-002&catalog_id=CAT-MOCK-2')
  const files = page.getByRole('group', { name: '文件查询结果' })
  const send = files.getByRole('button', { name: '派发 failed-sample.GEN' })
  await expect(send).toBeEnabled()
  const sidebar = page.locator('[data-slot="sidebar"][data-state]')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  for (const zoom of [1, 1.25, 2]) {
    for (const physical of [2560, 1920, 1440, 1280]) {
      const width = Math.floor(physical / zoom)
      await page.setViewportSize({ width, height: Math.floor(1000 / zoom) })
      // Below md the sidebar is an overlay, and doesn't reserve horizontal space.
      for (const state of width < 768 ? ['overlay'] : ['expanded', 'collapsed']) {
        await test.step(physical + ' / ' + zoom + ' / ' + state, async () => {
          if (state !== 'overlay') {
            if (await sidebar.getAttribute('data-state') !== state) await page.keyboard.press('Control+b')
            await expect(sidebar).toHaveAttribute('data-state', state)
          }
          await page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))))
          await checkColumns(files)
          if (physical === 2560 && zoom === 1) {
            const width = (await files.getByRole('table').boundingBox())!.width
            expect(width).toBeGreaterThanOrEqual(1440)
            expect(width).toBeLessThanOrEqual(1450)
          }
          await send.click({ trial: true })
        })
      }
    }
  }
  await page.locator('#file-keyword').fill('草稿未应用')
  await expect(files.getByRole('checkbox').first()).toBeDisabled()
  await expect(send).toBeDisabled()
})

test.describe('工人触控', () => {
  test.use({ hasTouch: true, viewport: { width: 1024, height: 820 } })
  test('任务行、勾选热区、固定操作和确认清单可触控', async ({ page }) => {
    await login(page, '/worker/tasks?start=2026-08-18&end=2026-08-18&line=Cutter01', 'browser-worker')
    const table = page.getByRole('group', { name: '工人任务明细' })
    const row = table.getByRole('row').filter({ hasText: 'OP-027' })
    await expect(row).toBeVisible()
    await checkColumns(table)
    expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(56)
    expect(await row.locator('td').nth(1).evaluate(el => parseFloat(getComputedStyle(el).fontSize))).toBeGreaterThanOrEqual(16)
    const confirm = row.getByRole('button', { name: '确认是我完成' })
    expect((await confirm.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    const checkbox = row.getByRole('checkbox')
    await checkbox.scrollIntoViewIfNeeded()
    const box = (await checkbox.boundingBox())!
    await page.touchscreen.tap(box.x + box.width / 2 + 21, box.y + box.height / 2)
    await expect(checkbox).toBeChecked()
    await page.getByRole('button', { name: '确认选中任务' }).tap()
    await expect(page.getByRole('table', { name: '待确认任务清单' })).toContainText('OP-027')
  })
})

test('车间翻页后长程序号和更正按钮不改变列位置，空余宽度不受本页内容影响', async ({ page }) => {
  const program = '长程序号-'.repeat(24) + 'T-02'
  const worker = '跨班组确认人'.repeat(12)
  await page.route('**/api/v1/workshop/range?*', async route => {
    const response = await route.fetch()
    const json = await response.json()
    if (json.data?.page === 2) {
      Object.assign(json.data.items[0], { program_no: program, confirmed_by: worker, confirmed_by_id: 'worker-2' })
    }
    await route.fulfill({ response, json })
  })
  await login(page, '/admin/reports/workshop?start=2026-08-18&end=2026-08-18&line=Cutter01')
  const table = page.getByRole('table', { name: '任务确认明细' })
  const widths = () => table.locator('thead th').evaluateAll(heads => heads.map(head => head.getBoundingClientRect().width))
  await expect(table.locator('tbody tr')).toHaveCount(10)
  const handle = table.getByRole('separator', { name: '调整程序号列宽' })
  const initial = await widths()
  await handle.press('ArrowRight')
  const adjusted = await widths()
  expect(adjusted[4]).toBe(initial[4] + 16)
  await page.getByRole('button', { name: '第 2 页', exact: true }).click()
  const row = table.getByRole('row').filter({ hasText: program })
  await expect(row).toBeVisible()
  await expect(row.getByTitle(program, { exact: true })).toBeVisible()
  await row.getByRole('button', { name: '更正' }).click({ trial: true })
  expect(await widths()).toEqual(adjusted)
  await handle.press('Home')
  expect(await widths()).toEqual(initial)
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
})
