// @vitest-environment jsdom
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import type { ProjectIssue } from '@/api/generated/types.gen'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import SystemHomeView from '@/views/SystemHomeView.vue'
import { session } from '@/state/session'
import { setDeviceCatalog } from '@/state/deviceContext'
import { resetAppState } from '../../fixtures/appState'

enableAutoUnmount(afterEach)
afterEach(() => {
  resetAppState()
  vi.restoreAllMocks()
})

const issue: ProjectIssue = {
  issue_id: '80fe8ad1-2daa-46b1-aab9-080adb192d28', author_id: 'other', author_name: '李明',
  title: '核对能耗', notes: '', revision: 1, created_at: '2026-11-01T08:00:00Z', completed_at: null,
}

const ok = (data: unknown) => Response.json({ success: true, data })
const page = new DOMWrapper(document.body)
function button(label: string) {
  const node = page.findAll('button').find(entry => entry.text() === label)
  if (!node) throw new Error('找不到按钮 ' + label)
  return node
}

async function home() {
  session.user = { user_id: 'me', role: 'admin', username: 'manager', display_name: '王宁', active: true }
  setDeviceCatalog({ default_device_id: '', items: [] })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/home', component: SystemHomeView },
    { path: '/admin/settings', name: 'settings', component: RouterView },
    { path: '/admin/pdm', name: 'pdm-statistics', component: RouterView },
  ] })
  await router.push('/admin/home')
  const view = mount(WorkspaceProviders, {
    attachTo: document.body, slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  const trigger = view.get('button[aria-haspopup="dialog"]')
  await trigger.trigger('click')
  await flushPromises()
  return trigger
}

test('协作完成、筛选及重新打开保留填写人，其他人不能删除', async () => {
  let record = { ...issue }
  const edits: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    if (url === '/api/v1/marking/report?view=overview') return ok(null)
    if (url === '/api/v1/project-issues') return ok([record])
    if (url !== '/api/v1/project-issues/' + issue.issue_id || init?.method !== 'PUT') throw new Error(String(url))
    const payload = JSON.parse(String(init.body))
    edits.push(payload)
    record = { ...record, revision: record.revision + 1, completed_at: payload.completed ? '2026-11-02T12:00:00Z' : null }
    return ok(record)
  })
  const trigger = await home()
  expect(trigger.text()).toContain('1 待处理')
  expect(page.get('[data-slot="avatar-fallback"]').text()).toBe('李')
  expect(page.get('[role="dialog"] li').text()).toContain('李明')
  expect(page.find('button[aria-label="删除：核对能耗"]').exists()).toBe(false)
  await page.get('[aria-label="标记完成：核对能耗"]').trigger('click')
  await flushPromises()
  expect(trigger.text()).not.toContain('1 待处理')
  await button('待处理').trigger('click')
  expect(page.find('[role="checkbox"]').exists()).toBe(false)
  await button('已完成').trigger('click')
  await page.get('[aria-label="重新打开：核对能耗"]').trigger('click')
  await flushPromises()
  expect(edits).toEqual([
    { title: issue.title, notes: '', completed: true, revision: 1 },
    { title: issue.title, notes: '', completed: false, revision: 2 },
  ])
  expect(trigger.text()).toContain('1 待处理')
})

test('新增时由服务端署名，删除需要确认', async () => {
  let rows: ProjectIssue[] = []
  const writes: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    if (url === '/api/v1/marking/report?view=overview') return ok(null)
    if (init?.method === 'POST') {
      const payload = JSON.parse(String(init.body))
      writes.push(payload)
      rows = [{ ...issue, ...payload, author_id: 'me', author_name: '王宁' }]
      return ok(rows[0])
    }
    if (init?.method === 'DELETE') {
      writes.push(url)
      rows = []
      return ok(true)
    }
    return ok(rows)
  })
  await home()
  const card = page.get('.home-issues-card')
  expect(card.text()).toContain('暂无待处理问题')
  expect(card.get('footer').text()).toBe('管理全部')
  await button('添加问题').trigger('click')
  await page.get('input[name="issue-title"]').setValue('  追踪工时  ')
  await page.get('textarea[name="issue-notes"]').setValue('与日报对照')
  await page.get('[role="dialog"] form').trigger('submit')
  await flushPromises()
  expect(writes).toEqual([{ title: '追踪工时', notes: '与日报对照' }])
  expect(page.get('[role="dialog"] li').text()).toContain('王宁')
  expect(card.get('footer').text()).toContain('已完成 0 / 1')
  await page.get('[aria-label="删除：追踪工时"]').trigger('click')
  await flushPromises()
  expect(writes).toHaveLength(1)
  await button('删除问题').trigger('click')
  await flushPromises()
  expect(writes[1]).toBe('/api/v1/project-issues/' + issue.issue_id + '?revision=1')
  expect(page.find('[role="checkbox"]').exists()).toBe(false)
})

test('多人同时编辑时保留草稿，核对新版本后再提交并保留对方的完成状态', async () => {
  let record = { ...issue }
  const updates: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    if (url === '/api/v1/marking/report?view=overview') return ok(null)
    if (init?.method !== 'PUT') return ok([record])
    const payload = JSON.parse(String(init.body))
    updates.push(payload)
    if (updates.length === 1) {
      record = { ...record, revision: 2, completed_at: '2026-11-02T14:00:00Z', notes: '已核对电耗' }
      return Response.json({ detail: '版本冲突' }, { status: 409 })
    }
    record = { ...record, notes: payload.notes, revision: 3 }
    return ok(record)
  })
  await home()
  await page.get('[aria-label="编辑：核对能耗"]').trigger('click')
  const field = page.get<HTMLTextAreaElement>('textarea[name="issue-notes"]')
  await field.setValue('已核对气耗')
  const form = page.get('[role="dialog"] form')
  await form.trigger('submit')
  await flushPromises()
  expect(field.element.value).toBe('已核对气耗')
  expect(form.text()).toContain('已核对电耗')
  expect(form.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)
  await field.setValue('已核对电耗和气耗')
  await button('已核对，继续编辑').trigger('click')
  await form.trigger('submit')
  await flushPromises()
  expect(updates[1]).toMatchObject({ revision: 2, completed: true, notes: '已核对电耗和气耗' })
  expect(page.get('[role="dialog"] li').text()).toContain('已核对电耗和气耗')
})

test.each([false, true])('首页直接完成问题，首次保存失败时保留待办并允许重试（失败 %s）', async failFirst => {
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  let record = { ...issue }
  const writes: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    if (url === '/api/v1/marking/report?view=overview') return ok(null)
    if (url === '/api/v1/project-issues') return ok([record])
    if (init?.method !== 'PUT') throw new Error(String(url))
    const payload = JSON.parse(String(init.body))
    writes.push(payload)
    await pending
    if (failFirst && writes.length === 1) return Response.json({ detail: '服务暂不可用' }, { status: 503 })
    record = { ...record, revision: 2, completed_at: '2026-11-02T12:00:00Z' }
    return ok(record)
  })
  session.user = { user_id: 'me', role: 'admin', username: 'manager', display_name: '王宁', active: true }
  setDeviceCatalog({ default_device_id: '', items: [] })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/home', component: SystemHomeView },
    { path: '/admin/settings', name: 'settings', component: RouterView },
    { path: '/admin/pdm', name: 'pdm-statistics', component: RouterView },
  ] })
  await router.push('/admin/home')
  const view = mount(WorkspaceProviders, {
    attachTo: document.body, slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  const issueRow = view.get('[aria-label="完成：核对能耗"]').element.closest('li')
  expect(issueRow?.textContent).toContain('核对能耗')
  expect(issueRow?.textContent).toContain('创建人：李明')
  await view.get('[aria-label="完成：核对能耗"]').trigger('click')
  await flushPromises()
  const add = view.get('button[aria-label="添加问题"]')
  expect(add.attributes('disabled')).toBeDefined()
  await add.trigger('click')
  expect(document.querySelector('[name="issue-title"]')).toBeNull()
  release()
  await flushPromises()
  if (failFirst) {
    expect(view.get('[role="alert"]').text()).toContain('完成状态保存失败')
    expect(view.text()).toContain('1 待处理')
    await view.get('[aria-label="完成：核对能耗"]').trigger('click')
    await flushPromises()
    expect(view.find('[role="alert"]').exists()).toBe(false)
  }
  const expected = { title: issue.title, notes: '', completed: true, revision: 1 }
  expect(writes).toEqual(failFirst ? [expected, expected] : [expected])
  expect(view.text()).toContain('待处理已清空')
  expect(add.attributes('disabled')).toBeUndefined()
  await add.trigger('click')
  await flushPromises()
  expect(document.querySelector('[name="issue-title"]')).not.toBeNull()
})
