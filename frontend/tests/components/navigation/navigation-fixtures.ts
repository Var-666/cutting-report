import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, beforeEach, vi } from 'vitest'
import { defineComponent } from 'vue'
import { resetDeviceContext } from '@/api/deviceContext'
import { getDeviceCatalog, getProductionLines } from '@/api/devices'
import { useDeviceSelection } from '@/composables/useDeviceSelection'
import router from '@/router'
import { session } from '@/state/session'
import type { DeviceCatalog } from '@/types/devices'

vi.mock('vue-router', async importOriginal => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return { ...actual, createWebHistory: actual.createMemoryHistory }
})

vi.mock('@/api/devices', () => ({ getProductionLines: vi.fn(), getDeviceCatalog: vi.fn() }))
vi.mock('@/layouts/AdminPageView.vue', () => ({ default: { name: 'AdminPageView', render: () => null } }))

export const catalog: DeviceCatalog = {
  default_device_id: 'cut-a',
  items: [
    { id: 'cut-a', type: 'cutting', name: '切割A', type_name: '切割', source_key: 'cutting', capabilities: [], home_path: '/admin/cutting/home', enabled: true },
    { id: 'cut-b', type: 'cutting', name: '切割B', type_name: '切割', source_key: 'cutting', capabilities: [], home_path: '/admin/cutting/home', enabled: true },
    { id: 'weld-a', type: 'welding', name: '焊接A', type_name: '焊接', source_key: 'welding', capabilities: [], home_path: '/admin/welding/reports', enabled: true },
  ],
}

enableAutoUnmount(afterEach)
beforeEach(async () => {
  vi.stubGlobal('scrollTo', vi.fn())
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, writable: true, value: vi.fn() })
  Object.defineProperty(Element.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() })
  session.ready = true
  session.user = { user_id: 'admin', username: 'admin', display_name: '管理员', role: 'admin', active: true }
  vi.mocked(getProductionLines).mockResolvedValue({ ...catalog, revision: 1, catalog: { lines: catalog.items } })
  vi.mocked(getDeviceCatalog).mockResolvedValue({ ...catalog, items: catalog.items.filter(line => line.type === 'cutting') })
  await router.push('/admin/home')
})
afterEach(() => {
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
  resetDeviceContext()
  localStorage.clear()
})

export function mountSelection() {
  let selection: ReturnType<typeof useDeviceSelection> | undefined
  mount(defineComponent({
    setup() {
      selection = useDeviceSelection()
      return () => null
    },
  }), { global: { plugins: [router] } })
  if (!selection) throw new Error('Device selection did not mount')
  return selection
}
