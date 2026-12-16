// @vitest-environment jsdom
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { NDialogProvider, NInputNumber } from 'naive-ui'
import { queryClient } from '../src/api/queryClient'
import ReportCacheSettings from '../src/components/ReportCacheSettings.vue'

enableAutoUnmount(afterEach)
afterEach(() => queryClient.clear())

test('a failed save retains edits, successful save reads the published settings once', async () => {
  const data = { current_seconds: 300, history_seconds: 86400, query_seconds: 30, refresh_seconds: 60 }
  const methods: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    expect(String(url)).toBe('/api/v1/database/report-cache')
    methods.push(init?.method ?? 'GET')
    if (init?.method !== 'PUT') return Response.json({ success: true, data })
    const payload = JSON.parse(String(init.body))
    expect(payload.current_seconds).toBe(600)
    if (methods.length === 2) return Response.json({ detail: 'failed' }, { status: 500 })
    data.current_seconds = 600
    return Response.json({ success: true, data: { message: 'ok' } })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: ReportCacheSettings }] })
  await router.push('/')
  const page = mount({ render: () => h(NDialogProvider, null, { default: () => h(RouterView) }) },
    { global: { plugins: [router] } })
  await flushPromises()
  page.getComponent(NInputNumber).vm.$emit('update:value', 600)
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(page.getComponent(NInputNumber).props('value')).toBe(600)
  expect(methods).toEqual(['GET', 'PUT'])
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(methods).toEqual(['GET', 'PUT', 'PUT', 'GET'])
  expect(page.get('button[type=submit]').attributes('disabled')).toBeDefined()
})
