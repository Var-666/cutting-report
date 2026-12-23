// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { h } from 'vue'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import SystemHomeView from '@/views/SystemHomeView.vue'
import { setDeviceCatalog, deviceSelection } from '@/state/deviceContext'
import { resetAppState, setAdminSession, setMemberSession } from '../../fixtures/appState'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  resetAppState()
})

test('拼板示例卡复用月报读数并可独立筛选和跳转，不改变当前设备，受限成员不可见', async () => {
  setAdminSession()
  setDeviceCatalog({ default_device_id: '', items: [{
    id: 'welding', type: 'welding', type_name: '焊接', name: '焊接线', source_key: 'weld',
    enabled: false, capabilities: [], home_path: '/admin/welding/reports',
  }] })
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    if (url !== '/api/v1/project-issues') throw new Error(String(url))
    return Response.json({ success: true, data: [] })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/home', component: SystemHomeView },
    { path: '/admin/marking/reports', name: 'marking-report', component: RouterView },
  ] })
  await router.push('/admin/home')
  const view = mount(WorkspaceProviders, {
    slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  const current = deviceSelection.id
  const selector = '[role="article"][aria-label="拼板流水线"]'
  const filters = view.get('[aria-label="按产线类型查看"]').findAll('button')
  expect(filters[0].text()).toContain('全部 2')
  expect(filters[2].text()).toContain('拼板流水线 1')
  await filters[1].trigger('click')
  expect(view.find(selector).exists()).toBe(false)
  await filters[2].trigger('click')
  const card = view.get(selector)
  expect(card.text()).toContain('演示数据')
  expect(card.text()).toContain('13,683.90')
  expect(card.text()).toContain('31.47')
  expect(card.text()).toContain('2026-12-17')
  setMemberSession('admin-home')
  await flushPromises()
  expect(view.text()).not.toContain('拼板流水线')
  setAdminSession()
  await flushPromises()
  await view.get(selector).get('button').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('marking-report')
  expect(deviceSelection.id).toBe(current)
  expect(fetch.mock.calls.every(([url]) => url === '/api/v1/project-issues')).toBe(true)
})
