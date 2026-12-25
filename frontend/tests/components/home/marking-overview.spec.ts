// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { h } from 'vue'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import { ToggleGroup } from '@/components/ui/toggle-group'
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

test('拼板卡片读取接口当月数据并可独立筛选和跳转，不改变当前设备，受限成员不可见', async () => {
  setAdminSession()
  setDeviceCatalog({ default_device_id: '', items: [{
    id: 'welding', type: 'welding', type_name: '焊接', name: '焊接线', source_key: 'weld',
    enabled: false, capabilities: [], home_path: '/admin/welding/reports',
  }] })
  const overview = '/api/v1/marking/report?view=overview'
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    if (url === overview) return Response.json({ success: true, data: {
      utilization: 62.35, length: 1234.5, sheets: 2, seconds: 5400,
      periods: [{ period: '2026-03-01', length: 1234.5 }],
      meta: { report_data: { data_as_of: '2026-03-01T05:46:00Z', stale: false, refreshing: false, refresh_failed: false } },
    } })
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
  view.findComponent(ToggleGroup).vm.$emit('update:modelValue', 'marking')
  await flushPromises()
  const card = view.get(selector)
  expect(card.text()).not.toContain('演示数据')
  expect(card.text()).toContain('1,234.50')
  expect(card.get('footer').text()).toContain('任务数 2 张')
  expect(card.get('footer').text()).toContain('任务时间 1.50 小时')
  expect(card.text()).not.toContain('62.35')
  expect(card.text()).toContain('13:46')
  const reads = () => fetch.mock.calls.filter(([url]) => url === overview).length
  expect(reads()).toBe(1)
  setMemberSession('admin-home')
  await flushPromises()
  expect(view.text()).not.toContain('拼板流水线')
  expect(reads()).toBe(1)
  setAdminSession()
  await flushPromises()
  await view.get(selector).get('button').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('marking-report')
  expect(deviceSelection.id).toBe(current)
  expect(fetch.mock.calls.every(([url]) => url === overview || url === '/api/v1/project-issues')).toBe(true)
})
