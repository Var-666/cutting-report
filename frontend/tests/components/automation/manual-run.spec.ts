// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import AutomationView from '@/views/AutomationView.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import { queryClient } from '@/api/queryClient'
import type { ManualRunPreview } from '@/api/generated/types.gen'

enableAutoUnmount(afterEach)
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

async function mountSchedules(conflict = false) {
  const posts: unknown[] = []
  const schedule = { ...preview, report_period: 'custom_time', run_time: '07:10', frequency: 'daily' }
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const path = new URL(String(input), 'http://localhost').pathname.split('/').pop()
    const ok = (data: unknown) => Response.json({ success: true, data })
    if (path === 'status') return ok({ automation_enabled: true, smtp: { enabled: true }, summary: {} })
    if (path === 'configuration') return ok({})
    if (path === 'deliveries') return ok({ items: [], total: 0, page: 1 })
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
  return { view, posts, open }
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
  const { view, open } = await mountSchedules(true)
  const dialog = await open()
  await dialog.findAll('button').find(button => button.text() === '确认发送给 2 人')!.trigger('click')
  await flushPromises()
  expect(view.text()).toContain('统计范围已变化，本次未提交')
  expect(view.text()).not.toContain('提交结果未确认')
  expect(view.get('.card-actions button[aria-haspopup="dialog"]').attributes('disabled')).toBeUndefined()
})
