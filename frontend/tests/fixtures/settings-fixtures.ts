import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NMessageProvider, NDialogProvider } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { queryClient } from '@/api/queryClient'
import { resetDeviceContext } from '@/api/deviceContext'
import AppSelect from '@/components/common/AppSelect.vue'
import AutomationView from '@/views/AutomationView.vue'
import DatabaseView from '@/views/DatabaseView.vue'
import { setupSoybeanComponents } from '@/vendor/soybean-admin/components'
import { stubTableLayout } from './table-layout-fixture.mjs'

enableAutoUnmount(afterEach)
afterEach(() => {
  resetDeviceContext()
  queryClient.clear()
})

export async function mountSettings(component: typeof AutomationView | typeof DatabaseView) {
  stubTableLayout()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component }, { path: '/away', component: { render: () => '已离开设置' } }],
  })
  await router.push('/')
  const wrapper = mount({
    render: () => h(NMessageProvider, {}, { default: () => h(NDialogProvider, {}, { default: () => h(RouterView) }) }),
  }, {
    attachTo: document.body,
    global: {
      plugins: [router, createPinia(), { install: setupSoybeanComponents }],
      components: { AppSelect },
      stubs: { teleport: true, transition: false, DatabaseSourcesPanel: true, ReportCacheSettings: true, MagicBoxSettings: true },
    },
  })
  await flushPromises()
  return { wrapper, router }
}

export const ok = (data: object) => Response.json({ success: true, data })
export const catalog = {
  default_device_id: 'Cutter01',
  items: [
    { id: 'Cutter01', name: '切割线', type: 'cutting' as const, enabled: true, source_key: 'cutting', type_name: '切割', capabilities: [], home_path: '/admin/cutting/home' },
    { id: 'weld-a', name: '焊接线', type: 'welding' as const, enabled: true, source_key: 'welding', type_name: '焊接', capabilities: [], home_path: '/admin/welding/reports' },
  ],
}
