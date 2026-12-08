// @vitest-environment jsdom

import assert from 'node:assert/strict'
import type { VueWrapper } from '@vue/test-utils'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDatePicker, NDialogProvider, NMessageProvider, NSelect } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import type { LocationQueryRaw, RouteComponent } from 'vue-router'
import { resetDeviceContext } from '../src/api/deviceContext'
import AppSelect from '../src/components/AppSelect.vue'
import OperationsOverviewView from '../src/views/OperationsOverviewView.vue'
import OperationsRecordsView from '../src/views/OperationsRecordsView.vue'
import { setupSoybeanComponents } from '../src/vendor/soybean-admin/components'
import { stubTableLayout } from './table-layout-fixture.mjs'

enableAutoUnmount(afterEach)
afterEach(resetDeviceContext)
const ok = (data: unknown) => Response.json({ success: true, data })
const button = (wrapper: VueWrapper, label: string) => {
  const match = wrapper.findAll('button').find(item => item.text() === label)
  assert.ok(match, label)
  return match
}

async function mountPage(component: RouteComponent, props = {}, query: LocationQueryRaw = {}) {
  stubTableLayout()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component, props },
      ...['operations-incidents', 'operations-logs', 'database-monitors', 'model-usage', 'configuration-diagnostics', 'automation'].map(name => ({
        name, path: '/' + name, component: { render: () => null },
      })),
    ],
  })
  await router.push({ path: '/', query })
  const page = mount({
    render: () => h(NMessageProvider, {}, { default: () => h(NDialogProvider, {}, { default: () => h(RouterView) }) }),
  }, {
    attachTo: document.body,
    global: {
      plugins: [router, createPinia(), { install: setupSoybeanComponents }],
      components: { AppSelect, NDatePicker },
      stubs: { teleport: true },
    },
  })
  await flushPromises()
  return page
}

test.each([['incidents', undefined], ['incidents', 'WARNING'], ['logs', undefined]])(
  '%s preserves applied severity filters and restores the default on reset (%s)', async (mode, initialLevel) => {
    const requests: URLSearchParams[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
      const url = new URL(String(input), 'https://fixture.example')
      expect(url.pathname).toBe('/api/v1/operations/' + mode)
      requests.push(url.searchParams)
      return ok({ items: [], total: 0, page: 1, page_size: 10, coverage_warnings: [], next_cursor: null })
    })
    const page = await mountPage(OperationsRecordsView, { mode }, initialLevel ? { level: initialLevel } : {})
    expect(requests[0].get('level')).toBe(initialLevel ?? null)
    expect(requests[0].get('min_level')).toBe(mode === 'incidents' && !initialLevel ? 'ERROR' : null)

    const showFilters = () => button(page, '筛选').trigger('click')
    const level = () => {
      const select = page.findAllComponents(NSelect).find(control => control.element.closest('label')?.textContent?.startsWith('级别'))
      assert.ok(select)
      return select
    }
    const appliedFilters = () => {
      const current = requests.at(-1)
      assert.ok(current)
      return current
    }
    const apply = async (value: string | null) => {
      level().vm.$emit('update:value', value)
      await page.get('form').trigger('submit')
      await flushPromises()
    }
    await showFilters()
    await apply(null)
    expect(appliedFilters().has('min_level')).toBe(false)
    expect(appliedFilters().has('level')).toBe(false)
    await showFilters()
    expect(level().props('value')).toBeUndefined()
    await button(page, '重置').trigger('click')
    expect(level().props('value')).toBe(mode === 'incidents' ? 'ERROR_PLUS' : undefined)
    if (mode === 'incidents') {
      await apply('ERROR_PLUS')
      expect(appliedFilters().get('min_level')).toBe('ERROR')
      await showFilters()
      await apply('WARNING')
      expect(appliedFilters().get('level')).toBe('WARNING')
      expect(appliedFilters().has('min_level')).toBe(false)
    }
  },
)

test('runtime roles paginate locally and retain or clamp the active page after refresh', async () => {
  let roles = Array.from({ length: 25 }, (_, index) => ({ role: 'worker', instance_id: `consumer-${index}`, state: 'healthy' }))
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    expect(String(input)).toBe('/api/v1/operations/status')
    return ok({ roles, monitors: [], work: [], postgres: 'healthy', consumers_ready: roles.length, consumers_expected: 25 })
  })
  const page = await mountPage(OperationsOverviewView, { statusOnly: true })
  const instances = () => page.findAll('tbody tr').map(row => row.findAll('td')[1]?.text()).filter(name => name?.startsWith('consumer-'))
  const activePage = () => page.get('[aria-current="page"]').text()
  const refresh = async () => { await button(page, '刷新').trigger('click'); await flushPromises() }
  expect(page.text()).toContain('共 25 条')
  expect(instances()).toEqual(roles.slice(0, 10).map(row => row.instance_id))
  await page.get('button[aria-label="第 3 页"]').trigger('click')
  expect(instances()).toEqual(roles.slice(20).map(row => row.instance_id))
  expect(fetch).toHaveBeenCalledTimes(1)
  await refresh()
  expect(activePage()).toBe('3')
  roles = roles.slice(0, 12)
  await refresh()
  expect(activePage()).toBe('2')
  expect(instances()).toEqual(['consumer-10', 'consumer-11'])
  roles = []
  await refresh()
  expect(activePage()).toBe('1')
  expect(instances()).toEqual([])
  expect(page.text()).toContain('共 0 条')
})
