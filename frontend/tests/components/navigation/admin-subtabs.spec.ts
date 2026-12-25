// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import AdminSubTabs from '@/layouts/modules/AdminSubTabs.vue'
import appRouter from '@/router'
import { setDeviceCatalog } from '@/state/deviceContext'
import { useRouteStore } from '@/store/modules/route'
import { resetAppState, setAdminSession } from '../../fixtures/appState'

enableAutoUnmount(afterEach)
afterEach(resetAppState)

test('设置功能菜单标明当前页，点击模型用量进入对应路由', async () => {
  setAdminSession()
  setDeviceCatalog({ items: [], default_device_id: '' })
  const pinia = createPinia()
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  await router.push('/admin/settings/database')
  const view = mount(AdminSubTabs, {
    props: { items: useRouteStore(pinia).settingsMenu!.children!, activeKey: 'database' },
    global: { plugins: [pinia, router] },
  })
  expect(view.findAll('button[aria-current="page"]').map(button => button.text())).toEqual(['数据库'])
  const usage = view.findAll('button').find(button => button.text() === '模型用量')!
  await usage.trigger('click')
  await expect.poll(() => router.currentRoute.value.path).toBe('/admin/settings/model-usage')
})
