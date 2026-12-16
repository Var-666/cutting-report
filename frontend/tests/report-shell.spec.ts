// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { flushPromises, mount } from '@vue/test-utils'
import { NDialogProvider } from 'naive-ui'
import { test } from 'vitest'
import * as Vue from 'vue'
import { createMemoryHistory, createRouter, RouterView, useRoute } from 'vue-router'
import AdminPageView from '../src/layouts/AdminPageView.vue'
import ReportsLayout from '../src/layouts/ReportsLayout.vue'
import { registerDeviceSwitchGuard, resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext'
import { useDeviceSelection } from '../src/composables/useDeviceSelection'
import { useUnsavedChanges } from '../src/composables/useUnsavedChanges'
import { changeDevice, deviceSelection } from '../src/state/devices'
import { cuttingLine, weldingLine } from './type-fixtures'

test('admin navigation retains the three report pages across other modules and discards them on device change', async t => {
  const device = Vue.ref('Cutter01')
  const mounted: string[] = [], destroyed: string[] = []
  const active = new Set<string>()
  let settingsReads = 0
  const report = (kind: string) => Vue.defineComponent({ setup() {
    const identity = `${device.value}:${kind}`
    mounted.push(identity)
    Vue.onActivated(() => active.add(identity))
    Vue.onDeactivated(() => active.delete(identity))
    Vue.onBeforeUnmount(() => { destroyed.push(identity); active.delete(identity) })
    return () => Vue.h('p', identity)
  } })
  const other = { render: () => Vue.h('p', '其他功能') }
  const router = createRouter({ history: createMemoryHistory(), routes: [{
    path: '/admin', component: { setup: () => {
      const route = useRoute()
      return () => Vue.h(AdminPageView, { ready: true, deviceId: device.value,
        devicePage: route.path.startsWith('/admin/reports') || route.path === '/admin/home', transitionName: '' })
    } }, children: [{ path: 'home', component: other }, { path: 'settings', component: RouterView,
      children: [{ path: 'database', component: { setup() { settingsReads++; return () => Vue.h('p', '数据库设置') } } }],
    }, {
      path: 'reports', component: ReportsLayout, children: [...['leadership', 'workshop', 'equipment'].map(kind => ({
        path: kind, name: kind, component: report(kind), meta: { keepAlive: true },
      })), { path: 'center', name: 'center', component: report('center') }],
    }],
  }] })
  await router.push('/admin/reports/workshop')
  const wrapper = mount(RouterView, { global: { plugins: [router] } })
  t.onTestFinished(() => wrapper.unmount())
  for (const kind of ['workshop', 'equipment', 'leadership']) {
    await router.push(`/admin/reports/${kind}`); await flushPromises()
    assert.deepEqual([...active], [`Cutter01:${kind}`])
    await router.push('/admin/home'); await flushPromises()
    assert.equal(active.size, 0, 'cached report work is paused outside the report module')
    assert.equal(destroyed.length, 0)
    await router.push(`/admin/reports/${kind}`); await flushPromises()
    assert.equal(mounted.filter(item => item === `Cutter01:${kind}`).length, 1)
  }
  await router.push('/admin/reports/center'); await flushPromises()
  await router.push('/admin/home'); await flushPromises()
  assert.ok(destroyed.includes('Cutter01:center'), 'noncached report jobs leave the page and stop their own work')
  await router.push('/admin/settings/database'); await flushPromises()
  assert.equal(settingsReads, 1, 'the inactive reports outlet must not mount a second settings page')
  await router.push('/admin/reports/leadership'); await flushPromises()
  device.value = 'Cutter02'
  await flushPromises()
  assert.deepEqual([...active], ['Cutter02:leadership'])
  assert.equal(destroyed.filter(item => item.startsWith('Cutter01:') && item !== 'Cutter01:center').length, 3)
  assert.equal(mounted.filter(item => item === 'Cutter02:leadership').length, 1)
})

test('switching production lines can leave a cached workshop report with a clean correction form', async t => {
  setDeviceCatalog({ default_device_id: 'cut', items: [
    cuttingLine('cut'), weldingLine('weld'),
  ] })
  deviceSelection.ready = true
  t.onTestFinished(resetDeviceContext)
  const Workshop = Vue.defineComponent({ setup() {
    const canDiscard = useUnsavedChanges(Vue.ref(false))
    Vue.onBeforeUnmount(registerDeviceSwitchGuard(useRoute().name, canDiscard))
    return () => Vue.h('h1', '切割车间报表')
  } })
  let weldingMounts = 0
  let weldingPauses = 0
  const Welding = { setup() {
    weldingMounts++
    Vue.onDeactivated(() => weldingPauses++)
    return () => Vue.h('h1', '焊接生产报表')
  } }
  const router = createRouter({ history: createMemoryHistory(), routes: [{
    path: '/admin',
    component: { setup() {
      const { enterLine } = useDeviceSelection()
      return () => Vue.h(NDialogProvider, {}, { default: () => [
        Vue.h('button', { onClick: () => enterLine('weld') }, '小组立焊接线'),
        Vue.h(AdminPageView, { ready: true, deviceId: deviceSelection.id, devicePage: true, transitionName: '' }),
      ] })
    } },
    children: [
      { path: 'reports', component: ReportsLayout, children: [
        { path: 'workshop', name: 'workshop-report', component: Workshop, meta: { keepAlive: true } },
      ] },
      { path: 'welding/reports', name: 'welding-report', component: Welding, meta: { line: 'welding' } },
      { path: 'settings', component: { render: () => Vue.h('h1', '设置') } },
    ],
  }] })
  router.afterEach((to, _from, failure) => {
    if (!failure && typeof to.query.line === 'string') changeDevice(to.query.line)
  })
  await router.push('/admin/reports/workshop')
  const wrapper = mount(RouterView, { global: { plugins: [router] } })
  t.onTestFinished(() => wrapper.unmount())
  await wrapper.get('button').trigger('click')
  await flushPromises()
  assert.equal(router.currentRoute.value.path, '/admin/welding/reports')
  assert.equal(deviceSelection.id, 'weld')
  assert.equal(wrapper.get('h1').text(), '焊接生产报表')
  await router.push('/admin/settings')
  await flushPromises()
  assert.equal(weldingPauses, 1)
  await router.push('/admin/welding/reports')
  await flushPromises()
  assert.equal(weldingMounts, 1)
  assert.equal(wrapper.get('h1').text(), '焊接生产报表')
})

test('profile report is visible on the first render after navigation and resets on line changes', async t => {
  const device = Vue.ref('profile-a')
  const router = createRouter({ history: createMemoryHistory(), routes: [{
    path: '/admin', component: { setup: () => () => Vue.h(AdminPageView, {
      ready: true, deviceId: device.value, devicePage: true, transitionName: 'fade-slide',
    }) },
    children: [
      { path: 'alarms', component: { render: () => Vue.h('p', 'alarms') } },
      { path: 'profile-cutting/reports', name: 'profile-cutting-report', component: { setup() {
        const line = device.value
        return () => Vue.h('output', line)
      } } },
    ],
  }] })
  await router.push('/admin/alarms')
  const wrapper = mount(RouterView, { global: { plugins: [router], stubs: { transition: false } } })
  t.onTestFinished(() => wrapper.unmount())
  await router.push('/admin/profile-cutting/reports')
  await Vue.nextTick()
  assert.equal(wrapper.get('output').text(), 'profile-a')
  device.value = 'profile-b'
  await Vue.nextTick()
  assert.equal(wrapper.get('output').text(), 'profile-b')
  await router.push('/admin/alarms')
  assert.equal(wrapper.find('output').exists(), false)
})
