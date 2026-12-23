#!/usr/bin/env node
import { createRequire } from 'node:module'
import { writeFileSync } from 'node:fs'
import { login } from '../../../../frontend/tests/e2e/session-fixture.ts'

const { chromium, expect } = createRequire(process.cwd() + '/frontend/package.json')('@playwright/test')
const [, , feature, port, out] = process.argv
const period = 'start=2026-08-18&end=2026-08-18'
const paths = {
  home: '/admin/home',
  calendar: '/admin/cutting/home?line=Cutter01',
  marking: '/admin/home',
  profile: '/admin/profile-cutting/reports?' + period + '&line=profile-cutting&task_status=exception&page=3',
  cutting: '/admin/reports/workshop?' + period + '&line=Cutter01',
  welding: '/admin/welding/reports?' + period + '&line=welding',
  devices: '/admin/settings/database',
  alarms: '/admin/alarms?line=Cutter01',
  navigation: '/admin/cutting-dispatch?line=Cutter01',
}
const browser = await chromium.launch()
const errors = [], events = []
try {
  const page = await browser.newPage({ baseURL: 'http://127.0.0.1:' + port, viewport: {width:1440, height:900} })
  page.setDefaultTimeout(15000)
  const shot = name => page.screenshot({ path: out + '/' + name + '.png', fullPage: true, animations: 'disabled' })
  const role = (type, name) => page.getByRole(type, { name, exact: true })
  const path = r => new URL(r.url()).pathname
  // 导航夹具未启用 PDM。逐条核对未启用响应，只匹配对应的浏览器资源错误。
  const disabledPdm = []
  let reportReceived
  page.on('pageerror', e => errors.push('pageerror ' + e.name))
  page.on('console', m => {
    if (m.type() !== 'error') return
    if (m.text().startsWith('Failed to load resource: the server responded with a status of 503 ')
      && disabledPdm.some(r => r.url() === m.location().url)) return
    errors.push('console.error line ' + m.location().lineNumber)
  })
  page.on('requestfailed', r => errors.push(path(r) + ' ' + r.failure()?.errorText))
  page.on('response', r => {
    if (path(r) === '/api/v1/profile-cutting/report') reportReceived = performance.now()
    const entry = [r.request().method(), path(r), r.status()].join(' ')
    if (path(r).startsWith('/api/')) events.push(entry)
    if (feature === 'navigation' && r.status() === 503
      && /^\/api\/v1\/pdm-statistics\/(overview|options|report|project-preference)$/.test(path(r))) {
      disabledPdm.push(r)
      return
    }
    if (r.status() >= 400) errors.push(entry)
  })
  async function check(endpoint, action, line, params = {}) {
    const [response] = await Promise.all([
      page.waitForResponse(r => path(r) === '/api/v1/' + endpoint && r.request().method() === 'GET'
        && (!line || r.request().headers()['x-production-line'] === line)
        && Object.entries(params).every(([key, value]) => new URL(r.url()).searchParams.get(key) === value)),
      action(),
    ])
    expect(response.status()).toBe(200)
    events.push({ endpoint, line, params })
  }
  const enter = () => login(page, paths[feature])
  const day = '2026-08-18'
  if (feature === 'alarms') await check('alarm-center', enter, undefined, {status:null})
  else if (feature === 'cutting') await check('workshop/range', enter, 'Cutter01', {start_date:day, end_date:day})
  else if (feature === 'welding') await check('welding/workpieces', enter, 'welding', {start:day, end:day})
  else if (feature === 'profile') await check('profile-cutting/report', enter, 'profile-cutting', {start:day, end:day, page:'1', task_status:null})
  else await enter()

  const status = await page.request.get('/api/v1/auth/status')
  expect(status.status()).toBe(200)
  expect((await status.json()).data).toMatchObject({ authenticated:true, user:{role:'admin'} })
  console.log('Doctor OK', paths[feature])
  events.push('doctor admin OK', paths[feature])
  if (feature === 'alarms') {
    const rows = role('group', '切割机告警事件').getByRole('row')
    const open = rows.filter({hasText:'E2E-OPEN'})
    const closed = rows.filter({hasText:'E2E-CLOSED'})
    await expect(open).toBeVisible()
    await expect(closed).toBeVisible()
    const button = role('button', '当前异常（1）')
    await button.hover()
    await shot('before')
    events.push('click 当前异常（1）')
    await check('alarm-center', () => button.click(), undefined, {status:'open'})
    await expect(button).toHaveAttribute('aria-pressed', 'true')
    await expect(open).toBeVisible()
    await expect(closed).toHaveCount(0)
  } else if (feature === 'home') {
    await expect(role('heading','生产总览')).toBeVisible()
    await expect(role('group','按产线类型查看')).toBeVisible()
    await expect(role('heading','项目问题清单')).toBeVisible()
    const overview = role('region', '产线总览')
    const checkColors = async theme => {
      const colors = []
      for (const name of ['20KW切割机', '30KW切割机', '40KW切割机', '小组立焊接线', '型材切割', '拼板流水线']) {
        const card = role('article', name)
        await expect(card).toHaveAttribute('aria-busy', 'false')
        await expect(card.locator('footer')).toContainText('任务数')
        await expect(card.locator('footer')).toContainText('任务时间')
        const icon = card.locator('.overview-icon')
        await expect(icon).toBeVisible()
        colors.push(await icon.evaluate(el => getComputedStyle(el).color))
      }
      expect(new Set(colors.slice(0, 3)).size).toBe(1)
      expect(new Set(colors).size).toBe(4)
      events.push({ theme, colors })
      await overview.screenshot({ path: out + '/lines-' + theme + '.png', animations: 'disabled' })
    }
    await checkColors('light')
    await shot('before')
    events.push('filter cutting lines')
    const filters = role('group', '按产线类型查看')
    await filters.getByRole('button', { name: /^切割/ }).click()
    await expect(role('article','20KW切割机')).toBeVisible()
    await expect(role('article','小组立焊接线')).toHaveCount(0)
    await filters.getByRole('button', { name: /^全部/ }).click()
    events.push('switch dark mode')
    await role('button', '切换到深色模式').click()
    await expect(role('button', '切换到浅色模式')).toBeVisible()
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
    await checkColors('dark')
  } else if (feature === 'calendar') {
    await expect(role('button', '型材切割')).toBeVisible()
    const calendar = role('article', '本月活跃日历')
    const today = calendar.locator('.is-today')
    await expect(today).toBeVisible()
    await expect(role('img', '近七天切割长度与设备工时趋势图')).toBeVisible()
    await expect(today).toHaveCSS('outline-style', 'solid')
    await expect(calendar.locator('.is-future[tabindex]')).toHaveCount(0)
    await today.hover()
    await expect(page.getByRole('tooltip')).toContainText(await today.getAttribute('aria-label'))
    await role('heading', '产线概览').hover()
    await expect(page.getByRole('tooltip')).toHaveCount(0)
    await page.waitForLoadState('networkidle')
    await shot('before')
    events.push('switch calendar to dark mode')
    await role('button', '切换到深色模式').click()
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
    await expect(today).toBeVisible()
    await role('heading', '产线概览').hover()
  } else if (feature === 'cutting') {
    const row = page.getByRole('table').getByRole('row').filter({hasText:'OP-027'})
    await expect(row).toBeVisible()
    await expect.poll(() => events.filter(event => event === 'POST /api/v1/analysis 200').length).toBe(1)
    await shot('before')
    events.push('verify inline sub-tabs and single sidebar')
    const subtabs = role('navigation', '功能菜单')
    const workshop = subtabs.getByRole('button', {name:'车间报表',exact:true})
    const primary = role('navigation', '公共功能与生产产线')
    const line = primary.getByRole('button',{name:'20KW切割机',exact:true})
    await expect(workshop).toHaveAttribute('aria-current', 'page')
    await expect(line).toBeVisible()
    events.push('reload workshop')
    await check('workshop/range', () => page.reload(), 'Cutter01', {start_date:day, end_date:day})
    await expect(row).toHaveCount(1)
    await expect(row).toBeVisible()
    await expect.poll(() => events.filter(event => event === 'POST /api/v1/analysis 200').length).toBe(2)
    await expect(line).toBeVisible()
    await expect(workshop).toBeVisible()
    await shot('expanded')
    events.push('collapse main navigation with keyboard and switch dark mode')
    await page.keyboard.press('Control+b')
    await expect(primary.getByRole('button', {name:'20KW切割机', exact:true})).toBeVisible()
    await expect(workshop).toBeVisible()
    await role('button', '切换到深色模式').click()
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
  } else if (feature === 'navigation') {
    await expect(role('heading', '文件派发')).toBeVisible()
    await expect(role('navigation', '功能菜单').getByRole('button', { name: '文件派发', exact: true })).toHaveAttribute('aria-current', 'page')
    await page.waitForLoadState('networkidle')
    await shot('before')
    events.push('navigate to settings')
    await page.getByRole('link', { name: '系统设置', exact: true }).click()
    await expect(page).toHaveURL(/\/admin\/settings\/database$/)
    await expect(role('navigation', '功能菜单').getByRole('button', { name: '数据库', exact: true })).toHaveAttribute('aria-current', 'page')
    await expect(role('group', '切割数据模式')).toBeVisible()
    await shot('settings')
    events.push('navigate to pdm statistics')
    await page.getByRole('button', { name: 'CSS资料统计', exact: true }).click()
    const pdmNav = role('navigation', 'CSS资料统计导航')
    await expect(pdmNav.getByRole('link', { name: '总览', exact: true })).toHaveAttribute('aria-current', 'page')
    await page.waitForLoadState('networkidle')
    await shot('pdm-overview')
    events.push('switch pdm tab to 按项目')
    await pdmNav.getByRole('link', { name: '按项目', exact: true }).click()
    await expect(pdmNav.getByRole('link', { name: '按项目', exact: true })).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#admin-main')).toContainText('PDM 数据源未启用')
    await page.waitForLoadState('networkidle')
    expect(disabledPdm.length).toBeGreaterThan(0)
    for (const response of disabledPdm) {
      expect((await response.json()).detail).toMatch(/^PDM 数据源未启用(，请先配置切割文件库连接)?$/)
    }
    await shot('pdm-project')
    events.push('switch dark mode on pdm project')
    await role('button', '切换到深色模式').click()
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
  } else if (feature === 'profile') {
    await expect(role('button', '型材切割')).toBeVisible()
    const track = page.locator('.pc-tl-track')
    await track.waitFor({ state: 'visible' })
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    const paintMs = Math.round(performance.now() - reportReceived)
    const elements = await track.locator('*').count()
    events.push({ paintMs, elements })
    console.log({ paintMs, elements })
    expect(elements).toBeLessThan(50)
    await expect(page.locator('.pc-tl-legend')).toContainText('01:00:00')
    await expect(page.locator('.pc-chart-body .report-chart svg')).toHaveCount(2)
    await shot('before')
    const box = await track.boundingBox()
    await track.hover({position:{x:box.width * 7.5 / 24, y:10}})
    await expect(page.locator('.pc-tl-tip')).toContainText('07:00:00 – 08:00:00')
    await track.hover({position:{x:box.width * 8.5 / 24, y:10}})
    await expect(page.locator('.pc-tl-tip')).toHaveCount(0)
    const details = role('table', '套料生产明细表')
    await expect(details.getByRole('columnheader')).toHaveText([
      '序号', '船号', '船名', '分段号', '任务名', '整料切割 (m)', '当日完工 (件)', '零件完工率', '开始时间', '结束时间',
    ])
    const rows = details.locator('tbody tr')
    await expect(rows).toHaveCount(3)
    await expect(rows.nth(0).getByRole('cell').nth(4)).toHaveText('分段梁 B')
    await expect(rows.nth(0).getByRole('cell').nth(6)).toHaveText('1')
    await expect(rows.nth(0).getByRole('cell').nth(7)).toHaveText('100.0%')
    await expect(rows.nth(0).getByTitle('套料累计完工 2 / 2 件')).toBeVisible()
    await expect(rows.nth(1).getByRole('cell').nth(6)).toHaveText('2')
    await expect(rows.nth(1).getByRole('cell').nth(7)).toHaveText('66.7%')
    await expect(rows.nth(2).getByRole('cell').nth(7)).toHaveText('—')
    await details.scrollIntoViewIfNeeded()
    await details.screenshot({ path: out + '/tasks.png', animations: 'disabled' })
    await shot('completed')
    await expect(role('group', '任务状态')).toHaveCount(0)
    await expect(page).toHaveURL(url => !url.searchParams.has('task_status') && !url.searchParams.has('page'))
    expect(events).not.toContain('GET /api/v1/profile-cutting/monthly 200')
    await check('profile-cutting/monthly', () => page.getByRole('tab', { name: /近 12 个月生产统计/ }).click(), 'profile-cutting')
    await expect(role('table', '近 12 个月型材切割生产统计表').getByRole('row')).toHaveCount(14)
    await page.locator('.pc-m-chart').scrollIntoViewIfNeeded()
    await expect(page.locator('.pc-m-chart .report-chart svg')).toBeVisible()
  } else if (feature === 'marking') {
    const link = role('link', '拼板流水线')
    await expect(link).toBeVisible()
    const card = role('article', '拼板流水线')
    await expect(card).toContainText('46.00')
    await expect(card).not.toContainText('演示数据')
    await page.waitForLoadState('networkidle')
    await shot('before')
    await link.click()
    await expect(page).toHaveURL(/\/admin\/marking\/reports$/)
    await expect(role('heading', '划线机生产报表')).toBeVisible()
    const tasks = role('table', '划线生产明细')
    await expect(tasks.getByRole('row')).toHaveCount(5)
    await expect(tasks.getByRole('columnheader')).toHaveCount(7)
    await expect(tasks).toContainText('T1-ZP3')
    await expect(page.locator('.pc-kpi-val strong')).toHaveText(['46.00', '4', '02:00:00', '69.57'])
    await expect(role('heading', '智能分析')).toBeVisible()
    await expect(role('img', '生产趋势').locator('svg')).toBeAttached()
    await page.setViewportSize({ width: 1440, height: 1840 })
    await expect(role('img', '加工时间趋势').locator('svg')).toBeAttached()
    await shot('report')
    await expect(role('heading', '任务加工时间轴')).toBeVisible()
    const equipment = role('region', '设备工时')
    await expect(equipment).toContainText('00:26:50')
    await expect(equipment).not.toContainText('%')
    await page.setViewportSize({ width: 1195, height: 985 })
    await expect(role('button', '划线长度')).toHaveCount(0)
    await expect(tasks.getByRole('row').last()).toBeInViewport({ ratio: 1 })
    await shot('time')
    await role('tab', '近 12 个月生产统计').click()
    await expect(role('table', '近12个月生产统计').getByRole('row')).toHaveCount(13)
    await role('button', '选择报表统计区间').click()
    await role('button', '上月完整').click()
    await role('button', '应用').click()
    await expect(role('region', '设备工时')).toHaveCount(0)
    await expect(page.locator('.analysis-panel')).toContainText('所选区间暂无完工任务')
    await expect(page.locator('.cb-trace-svg')).toHaveCount(0)
    expect(events.filter(e => typeof e === 'string' && /^(POST|PUT|PATCH|DELETE) .*\/(database|production-lines)/.test(e))).toEqual([])
    events.push('marking report: direct entry, task scope, monthly and missing data')
  } else if (feature === 'welding') {
    const waiting = page.getByLabel('当日稼动率与等待', {exact:true})
    const device = waiting.getByRole('group', {name:'设备 0',exact:true})
    await expect(device).toContainText('1.50')
    await expect(device).toContainText('25.0%')
    await expect(device).toHaveAttribute('title', /截至 12:00/)
    const serial = 'BROWSER-WELD-001'
    const row = page.getByRole('row').filter({has:role('cell',serial)})
    await expect(row.getByRole('cell',{name:'BROWSER-WELD',exact:true})).toBeVisible()
    await row.scrollIntoViewIfNeeded()
    await expect(row).toBeInViewport()
    await shot('before')
    events.push('Enter ' + serial)
    await check('welding/workpieces/jobs', () => row.press('Enter'), 'welding')
    await expect(page.getByLabel('工件焊接作业',{exact:true}).getByRole('cell',{name:serial,exact:true})).toHaveCount(2)
  } else {
    await expect(role('heading', '数据库')).toBeVisible()
    await expect(page.getByRole('cell', { name: /生产报表库/ })).toBeVisible()
    await expect(page.getByRole('cell', { name: /^小组立焊接线/ })).toBeVisible()
    await expect(page.getByRole('group', { name: '切割数据模式' })).toBeVisible()
    await shot('before')
    events.push('switch to 缓存与魔盒 and dark mode')
    await role('tab', '缓存与魔盒').click()
    await expect(role('heading', '统计缓存与刷新')).toBeVisible()
    await expect(role('heading', '魔盒派发')).toBeVisible()
    await shot('runtime')
    await role('button', '切换到深色模式').click()
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
    await page.getByRole('tab', { name: /^数据源/ }).click()
    await expect(page.getByRole('cell', { name: /生产报表库/ })).toBeVisible()
    expect(events.filter(e => typeof e === 'string' && /^(POST|PUT|PATCH|DELETE) .*\/(database|production-lines)/.test(e))).toEqual([])
  }
  await shot('after')
  if (feature === 'home') {
    const entry = role('button', '进入产线：拼板流水线')
    await entry.click({ trial: true, position: { x: 24, y: 72 } })
    await entry.press('Enter')
    await expect(role('heading', '划线机生产报表')).toBeVisible()
    await expect(role('table', '划线生产明细')).toBeVisible()
    events.push('open marking report from overview card with Enter')
  }
  if (feature === 'calendar') {
    await role('button', '型材切割').click()
    await expect(page.getByText('型材切割数据源未连接', { exact: true })).toBeVisible()
    await page.waitForLoadState('networkidle')
    expect(events.some(e => typeof e === 'string' && e.startsWith('GET /api/v1/profile-cutting/'))).toBe(false)
  }
  expect(errors).toEqual([])
  events.push('PASS')
  console.log('PASS', feature)
} finally {
  writeFileSync(out + '/result.json', JSON.stringify({feature, events, errors}, null, 2))
  await browser.close()
}
