// @vitest-environment jsdom
import { resetAppState, setAdminSession } from '../../fixtures/appState'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, onTestFinished, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import ThemeHeaderTools from '@/layouts/modules/ThemeHeaderTools.vue'
import { useRouteStore } from '@/store/modules/route'
import { setDeviceCatalog } from '@/state/deviceContext'

enableAutoUnmount(afterEach)
afterEach(resetAppState)

test('按设备和页面组合搜索，仅显示可用报表，清空后恢复菜单', async () => {
  setAdminSession()
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  const updateDevices = (second: string) => setDeviceCatalog({ default_device_id: 'Cutter01', items: ['20KW', second, '40KW'].map((name, index) => ({
    id: `Cutter0${index + 1}`, type: 'cutting', name: name + '切割机', type_name: '切割',
    source_key: 'production', capabilities: ['reports'], enabled: index < 2, home_path: '/admin/cutting/home',
  })) })
  updateDevices('30KW')
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/:pathMatch(.*)*', component: ThemeHeaderTools },
  ] })
  const pinia = createPinia()
  const routes = useRouteStore(pinia)
  mount(ThemeHeaderTools, { attachTo: document.body, global: { plugins: [pinia, router] } })
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
  await flushPromises()
  const view = new DOMWrapper(document.querySelector('[role="dialog"]')!)
  const search = view.get('input')
  const count = view.findAll('[role="option"]').length
  await search.setValue(' 30kw   车间 ')
  await flushPromises()
  expect(view.findAll('[role="option"]').map(item => item.text())).toEqual(['车间报表 · 30KW切割机'])
  expect(routes.searchMenus.find(item => item.label === '车间报表 · 30KW切割机')?.routePath).toBe('/admin/reports/workshop?line=Cutter02')
  await search.setValue('40KW 车间')
  expect(view.text()).toContain('未找到匹配的页面或产线')
  await search.setValue('')
  expect(view.findAll('[role="option"]')).toHaveLength(count)
  await search.setValue('35KW 车间')
  expect(view.findAll('[role="option"]')).toHaveLength(0)
  updateDevices('35KW')
  await flushPromises()
  const workshop = view.get('[role="option"]')
  expect(workshop.text()).toBe('车间报表 · 35KW切割机')
  await workshop.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/admin/reports/workshop?line=Cutter02')
})
