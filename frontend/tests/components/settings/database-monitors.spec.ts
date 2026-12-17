// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import DatabaseMonitorPanel from '@/components/database/DatabaseMonitorPanel.vue'
import { NDialogProvider, NTag } from 'naive-ui'
import { afterEach, test, vi } from 'vitest'
import type { DatabaseMonitor } from '@/api/generated/types.gen'
import { listDatabaseMonitors, saveDatabaseMonitor, deleteDatabaseMonitor, listDatabaseMonitorIncidents } from '@/api/databaseMonitors.ts'
import DatabaseMonitorTable from '@/components/database/DatabaseMonitorTable.vue'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'

enableAutoUnmount(afterEach)

function item(state: DatabaseMonitor['state'], changes: Partial<DatabaseMonitor> = {}): DatabaseMonitor {
  return { monitor_id: state, name: `数据库-${state}`, ip: '192.0.2.10', port: 1433, enabled: true, state,
    last_checked_at: 1000, last_success_at: 1000, failure_started_at: null, failures: 0, successes: 0, last_error: null, ...changes }
}
const props = { remove: async () => true, loading: false, busy: false, now: 1120, timezone: 'Asia/Shanghai', unavailable: false }

function table(items: DatabaseMonitor[], options: Partial<typeof props> = {}) {
  stubTableLayout()
  return mount(DatabaseMonitorTable, { props: { ...props, ...options, items } })
}

test('monitor table renders real states, complete text and management actions', () => {
  const rows = (['healthy', 'suspect', 'down', 'recovering', 'unknown'] as const).map(state => item(state))
  rows.push(item('paused', { enabled: false }))
  const name = '生产数据库以及关联业务的完整长名称'.repeat(5)
  const error = '网络或主机不可达，请核对服务端运行状况'.repeat(4)
  rows[2].name = name
  rows[2].last_error = error
  rows[2].failure_started_at = 940
  const wrapper = table(rows)
  const body = wrapper.findAll('tbody tr')
  assert.equal(body.length, 6)
  assert.deepEqual(wrapper.findAllComponents(NTag).map(tag => tag.text()),
    ['端口可达', '异常待确认', '连接不可用', '恢复确认中', '状态未知', '已暂停'])
  assert.deepEqual(body[2].findAll('td').map(cell => cell.text()).slice(0, 8),
    [name, '192.0.2.10', '1433', '连接不可用', '1970年01月01日 08:16:40', '1970年01月01日 08:15:40', '3 分钟', error])
  assert.deepEqual(body[2].findAll('button').map(button => button.text()), ['编辑', '暂停', '删除'])
  assert.deepEqual(body[5].findAll('button').map(button => button.text()), ['编辑', '启用', '删除'])
  assert.equal(wrapper.find('br').exists(), false)
})

test('stale or unreadable monitor state never reports a previously reachable port as healthy', () => {
  for (const changes of [{ now: 1181 }, { unavailable: true }]) {
    const wrapper = table([item('healthy')], changes)
    const tag = wrapper.getComponent(NTag)
    assert.equal(tag.props('type'), 'default')
    assert.equal(tag.text(), '状态未知')
  }
  const paused = table([item('paused', { enabled: false })], { unavailable: true })
  assert.equal(paused.getComponent(NTag).text(), '已暂停')
})

test('empty monitoring table explains how to add the first target', () => {
  const wrapper = table([])
  assert.equal(wrapper.findAll('tbody tr').length, 0)
  assert.ok(wrapper.text().includes('暂无监控目标，点击“添加监控”开始。'))
})

test('monitor API sends the intended endpoint without credentials or probe requests', async () => {
  const calls: (RequestInit & { url: string })[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    calls.push({ url: String(url), ...options })
    return Response.json({ success: true, data: { monitor_id: 'one', items: [] } })
  })
  await listDatabaseMonitors()
  await saveDatabaseMonitor({ name: '生产库', ip: '192.0.2.1', port: 1433 })
  await saveDatabaseMonitor({ name: '生产库', ip: '192.0.2.1', port: 1433, enabled: false }, 'one')
  await deleteDatabaseMonitor('one')
  await listDatabaseMonitorIncidents(2)
  assert.deepEqual(calls.map(call => call.method || 'GET'), ['GET', 'POST', 'PUT', 'DELETE', 'GET'])
  assert.equal(calls[4].url, '/api/v1/database-monitors/incidents/page?page=2&page_size=10')
  assert.deepEqual(JSON.parse(String(calls[1].body)), { name: '生产库', ip: '192.0.2.1', port: 1433 })
  assert.equal(JSON.parse(String(calls[2].body)).enabled, false)
})

test('monitor polls both lists, revalidates after a single pause and stops on navigation', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  stubTableLayout()
  let enabled = true
  const calls: string[] = []
  const response = (data: unknown) => Response.json({ success: true, data })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const path = new URL(String(input), 'http://localhost').pathname
    if (path.endsWith('/healthy') && init?.method === 'PUT') {
      calls.push('pause')
      enabled = JSON.parse(String(init.body)).enabled
      return response({})
    }
    if (path.endsWith('/incidents/page')) {
      calls.push('history')
      return response({ items: [], page: 1, total: 0 })
    }
    assert.equal(path, '/api/v1/database-monitors')
    calls.push('targets')
    return response({ items: [item('healthy', { enabled })], timezone: 'Asia/Shanghai' })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', component: DatabaseMonitorPanel }, { path: '/other', component: { render: () => null } },
  ] })
  await router.push('/')
  const wrapper = mount({ render: () => h(NDialogProvider, {}, { default: () => h(RouterView) }) }, {
    global: { plugins: [router] },
  })
  await flushPromises()
  const pair = ['targets', 'history']
  assert.deepEqual(calls, pair)
  await vi.advanceTimersByTimeAsync(15000)
  assert.deepEqual(calls, [...pair, ...pair])
  const pause = wrapper.findAll('button').find(button => button.text() === '暂停')
  assert.ok(pause)
  await pause.trigger('click')
  await flushPromises()
  assert.ok(wrapper.findAll('button').some(button => button.text() === '启用'))
  await router.push('/other')
  await vi.advanceTimersByTimeAsync(30000)
  assert.deepEqual(calls, [...pair, ...pair, 'pause', ...pair])
  vi.useRealTimers()
})
