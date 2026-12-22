// @vitest-environment jsdom
import { resetAppState, setMemberSession } from '../../fixtures/appState'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import AdminBreadcrumb from '@/layouts/modules/AdminBreadcrumb.vue'
import appRouter from '@/router'

enableAutoUnmount(afterEach)
afterEach(resetAppState)

async function breadcrumb(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  await router.push(path)
  const wrapper = mount(AdminBreadcrumb, {
    props: { lines: [{
      id: 'Cutter02', name: '30KW切割机', type: 'cutting', type_name: '切割', source_key: 'production',
      capabilities: [], enabled: true, home_path: '/admin/cutting/home',
    }] },
    global: { plugins: [router] },
  })
  const trail = () => wrapper.findAll('li:not([aria-hidden])').map(item => item.text())
  return { router, wrapper, trail }
}

test('从专业回到资料总览并切换到项目，只有末项标为当前页', async () => {
  const { router, wrapper, trail } = await breadcrumb('/admin/pdm-statistics?profession=内装&type=设备资料')
  expect(trail()).toEqual(['首页', 'CSS资料统计', '内装', '设备资料'])
  expect(wrapper.findAll('[aria-current="page"]').map(item => item.text())).toEqual(['设备资料'])
  await wrapper.get('a[href="/admin/pdm-statistics"]').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({})
  expect(trail()).toEqual(['首页', 'CSS资料统计'])
  await router.push({ query: { project: '', type: '详设图纸' } })
  expect(trail()).toEqual(['首页', 'CSS资料统计', '项目', '详设图纸'])
})

test('从车间报表返回同一条产线的概览，首页只显示当前页工作台', async () => {
  const { router, wrapper, trail } = await breadcrumb('/admin/reports/workshop?line=Cutter02')
  expect(trail()).toEqual(['首页', '30KW切割机', '生产报表', '车间报表'])
  const navigated = new Promise<void>(resolve => router.afterEach(() => resolve()))
  await wrapper.get('a[href="/admin/cutting/home?line=Cutter02"]').trigger('click')
  await navigated
  expect(router.currentRoute.value.query.line).toBe('Cutter02')
  expect(trail()).toEqual(['首页', '30KW切割机', '产线概览'])
  await router.push('/admin/home')
  expect(trail()).toEqual(['工作台'])
  expect(wrapper.get('[aria-current="page"]').text()).toBe('工作台')
  expect(wrapper.find('a').exists()).toBe(false)
})

test('仅获模型用量权限时不提供指向首页和数据库设置的上级链接', async () => {
  setMemberSession('model-usage')
  const { wrapper, trail } = await breadcrumb('/admin/settings/model-usage')
  expect(trail()).toEqual(['系统设置', '模型用量'])
  expect(wrapper.find('a').exists()).toBe(false)
})
