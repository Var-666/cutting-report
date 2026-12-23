// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import AdminAccountsView from '@/views/AdminAccountsView.vue'
import { deferred } from '../../fixtures/requests'

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

test('人员管理仅展示已提交关键词的 HR 检索结果，清空后焦点回到输入框', async () => {
  const first = deferred<Response>()
  const queries: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/auth/access/roles') {
      return Response.json({ success: true, data: { roles: [], permissions: [] } })
    }
    if (url.pathname === '/api/v1/auth/users') {
      return Response.json({ success: true, data: { items: [] } })
    }
    if (url.pathname !== '/api/v1/auth/hr-directory') throw new Error(url.pathname)
    queries.push(url.searchParams.get('query') ?? '')
    if (queries.length === 1) return first.promise
    return Response.json({ success: true, data: { items: [] } })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: AdminAccountsView }] })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body,
    slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  const view = wrapper.getComponent(AdminAccountsView)

  // Default two tabs: 人员管理 (active) + 角色管理.
  const tabs = view.findAll('[role="tab"]')
  expect(tabs.map(t => t.text().trim())).toEqual(['人员管理', '角色管理'])
  expect(tabs[0].attributes('aria-selected')).toBe('true')

  const input = view.get<HTMLInputElement>('input[name="personnel_keyword"]')
  const form = view.get('form[role="search"]')
  await input.setValue('甲')
  expect(queries).toEqual([])
  expect(view.find('p[role="status"]').exists()).toBe(false)

  await form.trigger('submit')
  await input.setValue('乙')
  first.resolve(Response.json({ success: true, data: { items: [{ display_name: '甲', external_id: '123', company_no: 'C1', group_no: 'G1' }] } }))
  await flushPromises()
  expect(view.find('tbody tr').exists()).toBe(false)
  expect(view.find('p[role="status"]').exists()).toBe(false)

  await form.trigger('submit')
  await flushPromises()
  expect(queries).toEqual(['甲', '乙'])
  expect(view.get('p[role="status"]').text()).toContain('未在 HR 人员库找到')

  await view.get('button[aria-label="清空"]').trigger('click')
  expect(input.element.value).toBe('')
  expect(document.activeElement).toBe(input.element)
  expect(view.find('p[role="status"]').exists()).toBe(false)
})
