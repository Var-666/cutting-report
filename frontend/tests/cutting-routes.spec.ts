// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { mount } from '@vue/test-utils'
import { test } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import CuttingLayout from '../src/layouts/CuttingLayout.vue'
import { cuttingRoutes } from '../src/router/cuttingRoutes.ts'

const page = { render: () => h('h1', '文件派发') }

test('file dispatch opens directly without a redundant one-item submenu', async t => {
  const router = routerForTest()
  await router.push('/admin/cutting-dispatch')
  const wrapper = mount(RouterView, { global: { plugins: [router] } })
  t.onTestFinished(() => wrapper.unmount())
  assert.equal(wrapper.get('h1').text(), '文件派发')
  assert.equal(wrapper.findAll('nav, [role="navigation"], a').length, 0)
})
function routerForTest() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: '/admin', component: RouterView, meta: { role: 'admin' },
      children: [{
        path: cuttingRoutes.path, meta: cuttingRoutes.meta, component: CuttingLayout,
        children: cuttingRoutes.children?.map((route) => 'component' in route && route.component
          ? { ...route, component: page } : route),
      }],
    }],
  })
}

test('file dispatch is the single canonical page', async () => {
  const router = routerForTest()
  await router.push('/admin/cutting-dispatch')
  assert.equal(router.currentRoute.value.name, 'cutting-dispatch')
  assert.equal(router.currentRoute.value.path, '/admin/cutting-dispatch')
  assert.equal(router.currentRoute.value.meta.title, '文件派发')
})

test('the previous push link resolves under admin and redirects to unified dispatch', async () => {
  const router = routerForTest()
  const path = '/admin/cutting-dispatch/push'
  assert.equal(router.resolve(path).meta.role, 'admin')
  await router.push(path)
  assert.equal(router.currentRoute.value.name, 'cutting-dispatch')
  assert.equal(router.currentRoute.value.path, '/admin/cutting-dispatch')
  assert.equal(router.currentRoute.value.meta.title, '文件派发')
})
