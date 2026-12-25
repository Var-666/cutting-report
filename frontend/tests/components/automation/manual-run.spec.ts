// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { resetAppState, setAdminSession, setMemberSession } from '../../fixtures/appState'
import { beforeEach, afterEach, expect, onTestFinished, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import AutomationView from '@/views/AutomationView.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import { queryClient } from '@/api/queryClient'
import type { ManualRunPreview } from '@/api/generated/types.gen'

beforeEach(setAdminSession)
enableAutoUnmount(afterEach)
afterEach(resetAppState)
afterEach(() => {
  vi.restoreAllMocks()
  queryClient.clear()
})

const preview: ManualRunPreview = {
  name: '夜班统计', schedule_id: 'night', enabled: false, report_type: 'workshop',
  query_start: '2026-12-20T17:00:00+08:00', query_end: '2026-12-21T07:00:00+08:00',
  timezone: 'Asia/Shanghai', report_date: '2026-12-21', device_ids: ['Cutter01', 'Cutter02'],
  recipients: ['first@example.com', 'second@example.com'], revision: 'a'.repeat(64),
}

async function mountSchedules({
  conflict = false, automatic = true, smtp = true, configured = true, enabled = false, failure = '', failedCount = 0,
} = {}) {
  const posts: unknown[] = []
  const server = { failedCount, unknownCount: 0, failure, deleted: [] as string[] }
  const schedule = { ...preview, enabled, last_status: failedCount ? 'failed' : null as string | null, next_run_at: '2026-12-22T07:10:00+08:00', report_period: 'custom_time', run_time: '07:10', frequency: 'daily' }
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    const path = url.pathname.split('/').pop()
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (path === server.failure) return Response.json({ detail: '服务暂不可用' }, { status: 503 })
    if (path === 'status') return ok({
      automation_enabled: automatic, smtp: { enabled: smtp, configured, port: 587 },
      summary: { schedule_total: 1, schedule_enabled: Number(enabled), delivery_failed: server.failedCount - server.deleted.length,
        delivery_unknown: server.unknownCount, delivery_pending: 0, delivery_sent: 0 },
    })
    if (path === 'configuration') return ok({})
    if (path === 'deliveries') {
      const page = Number(url.searchParams.get('page'))
      const search = url.searchParams.get('search') || ''
      const matches = Array.from({ length: server.failedCount + server.unknownCount }, (_, i) => ({
        delivery_id: String(i), schedule_name: '夜班统计' + i, recipients: preview.recipients,
        status: server.deleted.includes(String(i)) ? 'cancelled' : i < server.failedCount ? 'failed' : 'unknown',
        recipient_results: {}, created_at: '2026-12-21T07:10:00+08:00', last_error: '发送失败',
      })).filter(item => item.schedule_name.includes(search))
      return ok({ items: matches.slice((page - 1) * 10, page * 10), total: matches.length, page })
    }
    if (url.pathname.includes('/deliveries/') && init?.method === 'DELETE') {
      const deliveryId = url.pathname.split('/').at(-1)!
      server.deleted.push(deliveryId)
      schedule.last_status = 'cancelled'
      return ok({ deleted: true })
    }
    if (path === 'retry' && init?.method === 'POST') {
      schedule.last_status = 'email_pending'
      server.failedCount = 0
      return ok({ queued: true })
    }
    if (path === 'schedules') return ok({ items: [schedule] })
    if (path === 'run-preview') return ok(preview)
    if (path === 'run' && init?.method === 'POST') {
      posts.push(JSON.parse(String(init.body)))
      if (conflict) return Response.json({ detail: '统计范围已变化，本次未提交' }, { status: 409 })
      return ok({ run_id: 'r1', status: 'queued' })
    }
    throw new Error(String(input))
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: AutomationView }] })
  await router.push('/')
  const view = mount({ render: () => h(WorkspaceProviders, {}, { default: () => h(RouterView) }) }, {
    attachTo: document.body, global: { plugins: [createPinia(), router], components: { AppSelect } },
  })
  await flushPromises()
  const open = async () => {
    await view.get('.card-actions button[aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    return new DOMWrapper(document.body).get('[role="dialog"]')
  }
  return { view, posts, open, server }
}

test('暂停计划先核对实际区间和地址，取消不提交，重复点击只发一次', async () => {
  const { view, posts, open } = await mountSchedules()
  const dialog = await open()
  for (const text of ['2026-12-20 17:00 至 2026-12-21 07:00', '20KW切割机', '30KW切割机', ...preview.recipients, '仍保持暂停']) {
    expect(dialog.text()).toContain(text)
  }
  await dialog.findAll('button').find(button => button.text() === '取消')!.trigger('click')
  await flushPromises()
  expect(posts).toEqual([])
  const again = await open()
  const confirm = again.findAll('button').find(button => button.text() === '确认发送给 2 人')!
  await Promise.all([confirm.trigger('click'), confirm.trigger('click')])
  await flushPromises()
  expect(posts).toEqual([{ revision: preview.revision }])
  expect(view.get('.card-actions button[aria-haspopup="dialog"]').attributes('disabled')).toBeDefined()
  expect(view.text()).toContain('已提交')
})

test('区间变化明确提示未提交，允许重新核对', async () => {
  const { view, open } = await mountSchedules({ conflict: true })
  const dialog = await open()
  await dialog.findAll('button').find(button => button.text() === '确认发送给 2 人')!.trigger('click')
  await flushPromises()
  expect(view.text()).toContain('统计范围已变化，本次未提交')
  expect(view.text()).not.toContain('提交结果未确认')
  expect(view.get('.card-actions button[aria-haspopup="dialog"]').attributes('disabled')).toBeUndefined()
})

test.each([
  [{ automatic: false }, '自动化调度已暂停'],
  [{ smtp: false }, 'SMTP 发送已停用'],
  [{ configured: false }, 'SMTP 待配置'],
  [{ failure: 'status' }, '调度状态读取失败'],
  [{ failure: 'deliveries' }, '投递记录读取失败'],
] as const)('推送页在状态受限或读取失败时不报告畅通 %s', async (options, reason) => {
  const { view } = await mountSchedules({ ...options, enabled: true })
  const triage = view.get('.triage-card')
  expect(triage.text()).not.toContain('畅通')
  expect(triage.text()).toContain(reason)
  const timeline = view.get('.timeline-card')
  if (reason === '投递记录读取失败') {
    expect(view.get('[data-schedule-id="night"]').text()).toContain('下次')
    expect(view.get('.delivery-card').text()).toContain('邮件发送记录暂时无法读取')
  } else {
    expect(timeline.text()).toContain(reason)
    expect(timeline.text()).not.toContain('暂无计划')
    expect(view.get('.delivery-card').text()).not.toContain('邮件发送记录暂时无法读取')
    if (reason !== '调度状态读取失败') {
      expect(view.get('[data-schedule-id="night"]').text()).toContain(reason)
      expect(view.get('[data-schedule-id="night"]').text()).not.toContain('下次')
    }
  }
})

test('异常队列展示当前页全部异常，点击时间轴自动解除阻挡定位的筛选', async () => {
  const scroll = vi.fn()
  // jsdom lacks CSS.escape and scrolling. The fixture id is a plain identifier.
  vi.stubGlobal('CSS', { escape: (id: string) => id })
  const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView')
  HTMLElement.prototype.scrollIntoView = scroll
  onTestFinished(() => {
    vi.unstubAllGlobals()
    if (original) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', original)
    else Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView')
  })
  const { view } = await mountSchedules({ enabled: true, failedCount: 7 })
  const triage = view.get('.triage-card')
  expect(triage.text()).toContain('7 项')
  expect(triage.findAll('button').filter(item => item.text() === '重发')).toHaveLength(7)
  expect(triage.get('[aria-label="投递异常列表"]').text()).toContain('夜班统计6')
  expect(triage.text()).not.toContain('另有')

  const lane = view.get('[data-slot="timeline-lane"]')
  const search = view.get('input[aria-label="任务名称关键词"]')
  await search.setValue('夜班')
  await view.get('form[aria-label="定时任务检索"]').trigger('submit')
  await view.findAll('.schedule-filter button')[2].trigger('click')
  expect(view.find('[data-schedule-id="night"]').exists()).toBe(false)
  await lane.trigger('click')
  await flushPromises()
  expect(scroll.mock.contexts.at(-1)).toBe(view.get('[data-schedule-id="night"]').element)
  expect((search.element as HTMLInputElement).value).toBe('夜班')

  await search.setValue('无匹配')
  await view.get('form[aria-label="定时任务检索"]').trigger('submit')
  expect(view.find('[data-schedule-id="night"]').exists()).toBe(false)
  await lane.trigger('click')
  await flushPromises()
  expect((search.element as HTMLInputElement).value).toBe('')
  expect(view.get('[data-schedule-id="night"]').classes()).toContain('is-highlight')
  expect(scroll.mock.contexts.at(-1)).toBe(view.get('[data-schedule-id="night"]').element)
})

test('后台新增或处理异常后，检索、清空和翻页同步全局异常数量', async () => {
  const { view, server, posts } = await mountSchedules()
  const triage = view.get('.triage-card')
  const form = view.get('form[aria-label="邮件发送记录检索"]')
  expect(triage.text()).toContain('0 项')

  server.failedCount = 5
  server.unknownCount = 2
  await form.get('input').setValue('夜班统计')
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('7 项')
  expect(triage.get('[aria-label="投递异常列表"]').text()).toContain('夜班统计6')
  expect(triage.text()).not.toContain('另有')

  server.failedCount = 8
  await form.get('input').setValue('统计0')
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('10 项')
  expect(triage.text()).toContain('另有 9 项异常')

  server.failedCount = 11
  await form.get('button[aria-label="清空"]').trigger('click')
  await flushPromises()
  expect(triage.text()).toContain('13 项')
  expect(triage.text()).toContain('另有 3 项异常')

  server.failedCount = 10
  await view.get('.delivery-card button[aria-label$="下一页"]').trigger('click')
  await flushPromises()
  expect(triage.text()).toContain('12 项')
  expect(triage.text()).toContain('另有 10 项异常')
  expect(triage.findAll('button').filter(item => item.text() === '核对')).toHaveLength(2)

  server.failedCount = server.unknownCount = 0
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('当前无待核对或失败邮件')
  expect(triage.text()).not.toContain('另有')
  expect(posts).toEqual([])
})

test('汇总读取失败时不沿用旧总数，重新检索后恢复', async () => {
  const { view, server } = await mountSchedules({ failedCount: 7 })
  const form = view.get('form[aria-label="邮件发送记录检索"]')
  const triage = view.get('.triage-card')
  expect(triage.get('[aria-label="投递异常列表"]').text()).toContain('夜班统计6')
  expect(triage.text()).not.toContain('另有')
  server.failure = 'status'
  server.failedCount = 0
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('调度状态读取失败')
  expect(triage.text()).not.toContain('7 项')
  server.failure = ''
  server.unknownCount = 1
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('1 项')
  expect(triage.text()).toContain('核对')
  expect(triage.text()).not.toContain('读取失败')
})

test('投递记录与汇总交替失败时只使用本次可核实的数据，恢复后允许重发', async () => {
  const { view, server } = await mountSchedules({ failedCount: 7 })
  const form = view.get('form[aria-label="邮件发送记录检索"]')
  const triage = view.get('.triage-card')
  server.failure = 'deliveries'
  server.failedCount = 0
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('投递记录读取失败')
  expect(triage.text()).not.toContain('7 项')
  expect(view.find('[aria-label^="重新发送"]').exists()).toBe(false)
  expect(triage.text()).not.toContain('重发')
  server.failure = 'status'
  server.failedCount = 7
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).toContain('至少 7 项')
  expect(triage.text()).not.toContain('另有')
  expect(triage.text()).toContain('夜班统计6')
  expect(view.get('[aria-label^="重新发送"]').attributes('disabled')).toBeDefined()
  server.failure = ''
  await form.trigger('submit')
  await flushPromises()
  expect(triage.text()).not.toContain('至少')
  expect(view.get('[aria-label^="重新发送"]').attributes('disabled')).toBeUndefined()
})

test('手动重发后读取计划的最新状态，清除失败提示', async () => {
  const { view } = await mountSchedules({ failedCount: 1 })
  const card = view.get('[data-schedule-id="night"]')
  expect(card.text()).toContain('发送失败')
  await view.get('[aria-label^="重新发送"]').trigger('click')
  await flushPromises()
  expect(card.text()).toContain('等待发送')
  expect(card.text()).not.toContain('发送失败')
  expect(view.find('[aria-label^="重新发送"]').exists()).toBe(false)
})

test('删除前可以取消，确认后只移除选中的失败项，发送历史和待核对项保留', async () => {
  const { view, server } = await mountSchedules({ failedCount: 2 })
  server.unknownCount = 1
  const form = view.get('form[aria-label="邮件发送记录检索"]')
  await form.get('input').setValue('夜班')
  await form.trigger('submit')
  await flushPromises()
  const triage = view.get('.triage-card')
  expect(triage.findAll('[aria-label^="删除投递异常"]')).toHaveLength(2)
  for (const action of ['取消', '删除异常']) {
    await triage.get('[aria-label="删除投递异常：夜班统计1"]').trigger('click')
    await flushPromises()
    const dialog = new DOMWrapper(document.body).get('[role="alertdialog"]')
    expect(dialog.text()).toContain('夜班统计1')
    expect(dialog.text()).toContain('2026年12月21日 07:10:00')
    expect(server.deleted).toEqual([])
    await dialog.findAll('button').find(button => button.text() === action)!.trigger('click')
    await flushPromises()
  }
  expect(server.deleted).toEqual(['1'])
  expect(triage.text()).toContain('2 项')
  expect(triage.text()).not.toContain('夜班统计1')
  expect(triage.text()).toContain('核对')
  const rows = view.findAll('.delivery-card tbody tr')
  expect(rows).toHaveLength(3)
  expect(rows[1].text()).toContain('已取消')
  expect(rows[1].text()).toContain('发送失败')
  expect(rows[1].find('[aria-label^="重新发送"]').exists()).toBe(false)
  expect(rows[0].find('[aria-label^="重新发送"]').exists()).toBe(true)
})

test('删除请求失败时保留异常并允许重试，授权成员只能重发失败项', async () => {
  const { view, server } = await mountSchedules({ failedCount: 1 })
  server.failure = '0'
  await view.get('[aria-label^="删除投递异常"]').trigger('click')
  await flushPromises()
  const dialog = new DOMWrapper(document.body).get('[role="alertdialog"]')
  await dialog.findAll('button').find(button => button.text() === '删除异常')!.trigger('click')
  await flushPromises()
  expect(view.text()).toContain('服务暂不可用')
  expect(view.get('[aria-label^="删除投递异常"]').attributes('disabled')).toBeUndefined()
  expect(server.deleted).toEqual([])
  setMemberSession('automation')
  await flushPromises()
  expect(view.find('[aria-label^="删除投递异常"]').exists()).toBe(false)
  expect(view.get('.triage-card').text()).toContain('重发')
})

test('新建推送计划时设备选择为必填，保留唯一的表单字段', async () => {
  const { view } = await mountSchedules()
  await view.findAll('button').find(button => button.text() === '新建任务')!.trigger('click')
  await flushPromises()
  const form = document.querySelector<HTMLFormElement>('#automation-schedule-form')!
  const field = form.querySelector<HTMLSelectElement>('select[name="schedule_device"]')!
  expect(field.required).toBe(true)
  expect(field.closest('[data-slot="field"]')?.querySelector('[role="combobox"]')?.getAttribute('aria-required')).toBe('true')
  expect(form.querySelectorAll('[name="schedule_device"]')).toHaveLength(1)
})
