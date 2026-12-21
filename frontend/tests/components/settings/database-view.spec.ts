// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, expect, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import DatabaseView from '@/views/DatabaseView.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import { resetAppState } from '../../fixtures/appState'
import { deferred } from '../../fixtures/requests'

enableAutoUnmount(afterEach)
afterEach(() => {
  resetAppState()
  vi.restoreAllMocks()
})

test('迟到的数据库状态不覆盖连接测试输入，测试结果只属于已提交的参数', async () => {
  const status = deferred<Response>()
  const saved = { host: 'saved.example', port: 1433, database: 'production', username: 'reader', password_configured: true }
  const inputs: { line: string | null; body: unknown }[] = []
  const ok = (data: unknown) => Response.json({ success: true, data })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    switch (url.pathname) {
      case '/api/v1/production-lines':
        return ok({ default_device_id: 'Cutter01', items: [{ id: 'Cutter01', name: '切割线', type: 'cutting', enabled: true }] })
      case '/api/v1/database/status':
        return status.promise
      case '/api/v1/database/configuration':
        return ok({ production: saved, worker: saved, file: saved, data_source_mode: 'sqlserver', welding: null })
      case '/api/v1/database/sources':
        return ok({ items: [] })
      case '/api/v1/configuration/magic-box':
        return ok({ gateway: '', machine_ips: [] })
      case '/api/v1/database/report-cache':
        return ok({ current_seconds: 60, history_seconds: 600, query_seconds: 5, refresh_seconds: 60 })
      case '/api/v1/database/test-connection':
        inputs.push({ line: new Headers(init?.headers).get('X-Production-Line'), body: JSON.parse(String(init?.body)) })
        return ok({ database: 'trial', elapsed_ms: 25 })
      default:
        throw new Error(url.pathname)
    }
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: DatabaseView }] })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body, slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router], components: { AppSelect } },
  })
  await flushPromises()
  const view = wrapper.getComponent(DatabaseView)
  const host = view.get<HTMLInputElement>('input[name="test_host"]')
  await host.setValue('trial.example')
  status.resolve(ok({ mode: 'sqlserver', configured_host: saved.host, configured_database: saved.database, driver: 'ODBC' }))
  await flushPromises()
  expect(host.element.value).toBe('trial.example')
  expect(view.get('.saved-connection-table').text()).toContain('saved.example:1433')
  await view.get('input[name="test_database"]').setValue('trial')
  await view.get('input[name="test_username"]').setValue('reader')
  await view.get('input[name="test_password"]').setValue('test-only')
  await view.get('form.connection-form').trigger('submit')
  await flushPromises()
  expect(inputs).toMatchObject([{ line: 'Cutter01', body: { host: 'trial.example', database: 'trial' } }])
  expect(view.get('.connection-form + [role="status"]').text()).toContain('trial')
  await host.setValue('other.example')
  expect(view.find('.connection-form + [role="status"]').exists()).toBe(false)
})
