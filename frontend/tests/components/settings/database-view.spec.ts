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

const ok = (data: unknown) => Response.json({ success: true, data })

function mockBaseFetch(overrides: Record<string, () => Promise<Response>> = {}) {
  const saved = { host: 'saved.example', port: 1433, database: 'production', username: 'reader', password_configured: true }
  const inputs: { line: string | null; body: unknown }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (overrides[url.pathname]) return overrides[url.pathname]()
    switch (url.pathname) {
      case '/api/v1/production-lines':
        return ok({ default_device_id: 'Cutter01', items: [
          { id: 'Cutter01', name: '20KW切割机', type: 'cutting', enabled: true, source_key: 'cut_shared' },
          { id: 'Cutter02', name: '30KW切割机', type: 'cutting', enabled: true, source_key: 'cut_shared' },
          { id: 'welding', name: '小组立焊接线', type: 'welding', enabled: false, source_key: 'welding-production' },
          { id: 'profile-cutting', name: '型材切割', type: 'profile_cutting', enabled: true, source_key: 'profile-cutting-production' },
        ] })
      case '/api/v1/database/status':
        return ok({ mode: 'sqlserver', configured_host: saved.host, configured_database: saved.database, driver: 'ODBC', pyodbc_installed: true, connection_configured: true, all_queries_ready: true })
      case '/api/v1/database/configuration':
        return ok({
          production: saved, worker: saved, file: saved, data_source_mode: 'sqlserver',
          welding: new Headers(init?.headers).get('X-Production-Line') === 'welding'
            ? { enabled: false, host: '', port: 3306, database: 'weld', username: '', password_configured: false, timezone: 'Asia/Shanghai' }
            : null,
          worker_database_auth_enabled: false, file_database_enabled: false,
        })
      case '/api/v1/database/sources':
        return ok({ items: [] })
      case '/api/v1/database-monitors':
        return ok({ items: [], timezone: 'Asia/Shanghai' })
      case '/api/v1/database-monitors/incidents/page':
        return ok({ items: [], total: 0, page: 1, page_size: 10 })
      case '/api/v1/configuration/magic-box':
        return ok({ gateway: '', machine_ips: [], revision: 1, configured: false, can_import: false })
      case '/api/v1/database/report-cache':
        return ok({ current_seconds: 60, history_seconds: 600, query_seconds: 5, refresh_seconds: 60 })
      case '/api/v1/database/test-connection':
        inputs.push({ line: new Headers(init?.headers).get('X-Production-Line'), body: JSON.parse(String(init?.body)) })
        return ok({ database: 'trial', elapsed_ms: 25 })
      default:
        throw new Error(url.pathname)
    }
  })
  return { saved, inputs }
}

async function mountDatabaseView() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: DatabaseView }] })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body,
    slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router], components: { AppSelect } },
  })
  await flushPromises()
  return wrapper
}

test('迟到的数据库状态不覆盖连接测试输入，测试结果只属于已提交的参数', async () => {
  const status = deferred<Response>()
  const { saved, inputs } = mockBaseFetch({
    '/api/v1/database/status': () => status.promise,
  })
  const wrapper = await mountDatabaseView()
  const view = wrapper.getComponent(DatabaseView)
  // 共享 source_key 时隐藏“配置对象”下拉
  expect(view.find('[aria-label="配置对象"]').exists()).toBe(false)
  expect(view.get('.saved-connection-table').text()).toContain('saved.example:1433')
  expect(view.get('.saved-connection-table').text()).toContain('20KW / 30KW 共用')

  await view.findAll('button').find(btn => btn.text() === '临时测试')!.trigger('click')
  await flushPromises()
  const host = document.querySelector<HTMLInputElement>('input[name="test_host"]')!
  host.value = 'trial.example'
  host.dispatchEvent(new Event('input'))
  status.resolve(ok({ mode: 'sqlserver', configured_host: saved.host, configured_database: saved.database, driver: 'ODBC' }))
  await flushPromises()
  expect(host.value).toBe('trial.example')

  const fill = async (name: string, val: string) => {
    const el = document.querySelector<HTMLInputElement>(`input[name="${name}"]`)!
    el.value = val
    el.dispatchEvent(new Event('input'))
    await flushPromises()
  }
  await fill('test_database', 'trial')
  await fill('test_username', 'reader')
  await fill('test_password', 'test-only')
  document.querySelector<HTMLFormElement>('form.connection-form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  await flushPromises()
  expect(inputs).toMatchObject([{ line: 'Cutter01', body: { host: 'trial.example', database: 'trial' } }])
  expect(document.querySelector('.connection-form + [role="status"]')?.textContent).toContain('trial')
  host.value = 'other.example'
  host.dispatchEvent(new Event('input'))
  await flushPromises()
  expect(document.querySelector('.connection-form + [role="status"]')).toBeNull()
})

test('焊接未配库时可直接填写连接，生产库与焊接库均无开关', async () => {
  mockBaseFetch()
  const view = await mountDatabaseView()
  const rows = view.findAll('tr')
  const welding = rows.find(item => item.text().includes('小组立焊接线'))!
  expect(welding.find('[role="switch"]').exists()).toBe(false)
  expect(rows.find(item => item.text().includes('生产报表库'))!.find('[role="switch"]').exists()).toBe(false)
  expect(view.find('[aria-label="启用工人 HR 库"]').exists()).toBe(true)
  await welding.findAll('button').find(button => button.text() === '编辑')!.trigger('click')
  await flushPromises()
  const form = document.querySelector<HTMLFormElement>('#separate-welding-form')!
  expect(form.querySelector<HTMLInputElement>('[name="sep_weld_host"]')?.required).toBe(true)
  expect(form.querySelector<HTMLInputElement>('[name="sep_weld_password"]')?.required).toBe(true)
  expect(form.querySelector('[role="switch"]')).toBeNull()
})

test.each([
  ['profile-cutting-production', '型材库'],
  ['cut_shared', '切割扩展库'],
])('%s 自动取数，列表及编辑表单无启停开关，其他扩展库保留开关', async (id, name) => {
  const source = {
    engine: 'sqlserver', enabled: true, host: 'profile.invalid', port: 1433, database: 'sc_ODS_xingcai',
    username: 'reader', password_configured: true, configured: true, references: [],
  }
  mockBaseFetch({
    '/api/v1/database/sources': async () => ok({ items: [
      { ...source, id, name },
      { ...source, id: 'quality', name: '质检库', database: 'quality' },
    ] }),
  })
  const view = await mountDatabaseView()
  const row = view.findAll('tr').find(item => item.text().includes(name))!
  expect(row.find('[role="switch"]').exists()).toBe(false)
  expect(view.find('[aria-label="启用质检库"]').exists()).toBe(true)
  await row.findAll('button').find(button => button.text() === '编辑')!.trigger('click')
  await flushPromises()
  const form = document.querySelector<HTMLFormElement>('#database-source-form')!
  expect(form.querySelector<HTMLInputElement>('[aria-label="数据源 ID"]')?.value).toBe(id)
  expect(form.textContent).not.toContain('启用数据源')
})

test('统一展示核心、扩展和仅监控行，有未恢复故障时自动展开故障记录', async () => {
  const now = Math.floor(Date.now() / 1000)
  mockBaseFetch({
    '/api/v1/database/sources': () => Promise.resolve(ok({
      items: [{
        id: 'quality', name: '质检只读库', engine: 'sqlserver', enabled: true, host: '10.0.0.28', port: 1433,
        database: 'qa_readonly', username: 'qa_reader', password_configured: true, configured: true,
        references: [], connect_timeout: 5, query_timeout: 120, driver: 'ODBC Driver 18 for SQL Server',
        encrypt: true, trust_server_certificate: true, legacy_tls: false, pool_size: 4,
        sql_max_concurrent: null, charset: 'utf8mb4', readonly: true, isolation_level: 'REPEATABLE READ',
      }],
    })),
    '/api/v1/database-monitors': () => Promise.resolve(ok({
      timezone: 'Asia/Shanghai',
      items: [
        { monitor_id: 'm1', name: '质检只读库', ip: '10.0.0.28', port: 1433, enabled: true, state: 'down', last_checked_at: now, failure_started_at: now - 300, last_error: 'timeout' },
        { monitor_id: 'm2', name: '老 ERP 库', ip: '10.0.0.99', port: 1433, enabled: true, state: 'healthy', last_checked_at: now, failure_started_at: null, last_error: '' },
      ],
    })),
    '/api/v1/database-monitors/incidents/page': () => Promise.resolve(ok({
      total: 1, page: 1, page_size: 10,
      items: [{ incident_id: 'i1', monitor_id: 'm1', name: '质检只读库', ip: '10.0.0.28', port: 1433, started_at: now - 300, ended_at: null, end_reason: null, last_error: 'timeout' }],
    })),
  })
  const wrapper = await mountDatabaseView()
  const tableText = wrapper.get('.saved-connection-table').text()
  expect(tableText).toContain('生产报表库')
  expect(tableText).toContain('核心')
  expect(tableText).toContain('质检只读库')
  expect(tableText).toContain('扩展')
  expect(tableText).toContain('连接不可用')
  expect(tableText).toContain('老 ERP 库')
  expect(tableText).toContain('仅监控')
  expect(tableText).toContain('端口可达')
  // 有未恢复故障时自动展开故障记录
  expect(wrapper.get('[data-slot="fault-strip-toggle"]').attributes('aria-expanded')).toBe('true')
  expect(wrapper.text()).toContain('1 条连接异常')
})
