// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, onTestFinished, test, vi } from 'vitest'
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { useRouteStore } from '@/store/modules/route'
import { resetDeviceContext, setDeviceCatalog } from '@/state/deviceContext'

enableAutoUnmount(afterEach)
afterEach(resetDeviceContext)

test('按设备和页面组合搜索，仅显示可用报表，清空后恢复菜单', async () => {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  setDeviceCatalog({ default_device_id: 'Cutter01', items: ['20KW', '30KW', '40KW'].map((name, index) => ({
    id: `Cutter0${index + 1}`, type: 'cutting', name: name + '切割机', type_name: '切割',
    source_key: 'production', capabilities: ['reports'], enabled: index < 2, home_path: '/admin/cutting/home',
  })) })
  const routes = useRouteStore(createPinia())
  const view = mount({
    components: { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList },
    setup: () => ({ items: routes.searchMenus }),
    template: `<Command><CommandInput/><CommandList><CommandEmpty>无匹配</CommandEmpty>
      <CommandGroup><CommandItem v-for="item of items" :key="item.routePath" :value="item.routePath">{{ item.label }}</CommandItem></CommandGroup>
      </CommandList></Command>`,
  }, { attachTo: document.body })
  await flushPromises()
  const search = view.get('input')
  const count = view.findAll('[role="option"]').length
  await search.setValue(' 30kw   车间 ')
  await flushPromises()
  expect(view.findAll('[role="option"]').map(item => item.text())).toEqual(['车间报表 · 30KW切割机'])
  expect(routes.searchMenus.find(item => item.label === '车间报表 · 30KW切割机')?.routePath).toBe('/admin/reports/workshop?line=Cutter02')
  await search.setValue('40KW 车间')
  expect(view.text()).toContain('无匹配')
  await search.setValue('')
  expect(view.findAll('[role="option"]')).toHaveLength(count)
})
