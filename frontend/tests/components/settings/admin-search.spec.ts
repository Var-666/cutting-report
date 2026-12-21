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

test('管理员搜索仅展示已提交关键词的结果，清空后焦点回到输入框', async () => {
  const first = deferred<Response>()
  const queries: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/auth/admins') return Response.json({ success: true, data: { items: [] } })
    if (url.pathname !== '/api/v1/auth/hr-directory') throw new Error(url.pathname)
    queries.push(url.searchParams.get('query') ?? '')
    if (queries.length === 1) return first.promise
    return Response.json({ success: true, data: { items: [] } })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: AdminAccountsView }] })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body, slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  const view = wrapper.getComponent(AdminAccountsView)
  const input = view.get<HTMLInputElement>('input[name="hr_keyword"]')
  const form = view.get('form')
  await input.setValue('甲')
  expect(queries).toEqual([])
  expect(view.find('p[role="status"]').exists()).toBe(false)
  await form.trigger('submit')
  await input.setValue('乙')
  first.resolve(Response.json({ success: true, data: { items: [{ display_name: '甲', external_id: '123' }] } }))
  await flushPromises()
  expect(view.find('article').exists()).toBe(false)
  expect(view.find('p[role="status"]').exists()).toBe(false)
  await form.trigger('submit')
  await flushPromises()
  expect(queries).toEqual(['甲', '乙'])
  expect(view.get('p[role="status"]').isVisible()).toBe(true)
  await view.get('button[aria-label="清空"]').trigger('click')
  expect(input.element.value).toBe('')
  expect(document.activeElement).toBe(input.element)
  expect(view.find('p[role="status"]').exists()).toBe(false)
})
