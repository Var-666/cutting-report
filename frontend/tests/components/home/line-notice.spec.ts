// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { Toaster } from 'vue-sonner'
import SystemHomeView from '@/views/SystemHomeView.vue'
import { resetAppState } from '../../fixtures/appState'
import { setDeviceCatalog } from '@/state/deviceContext'
import appRouter from '@/router'

enableAutoUnmount(afterEach)
afterEach(resetAppState)

test('失效的产线链接仅弹出一次通知，保留首页的其他参数和定位', async () => {
  setDeviceCatalog({ default_device_id: '', items: [] })
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  await router.push('/admin/home?report_line_unavailable=1&view=all#production-overview')
  const view = mount({ render: () => h('div', [h(SystemHomeView), h(Toaster)]) }, {
    global: { plugins: [router] },
  })
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/admin/home?view=all#production-overview')
  expect(view.find('.system-home [role="alert"]').exists()).toBe(false)
  expect(view.findAll('[data-sonner-toast]')).toHaveLength(1)
  expect(view.get('[data-sonner-toast]').text()).toContain('产线不可用')
  expect(view.get('[data-close-button]').isVisible()).toBe(true)
})
