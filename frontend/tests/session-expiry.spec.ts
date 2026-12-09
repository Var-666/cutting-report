import assert from 'node:assert/strict'
import { afterEach, beforeEach, test, vi } from 'vitest'
import { createRouter, createMemoryHistory } from 'vue-router'
import { deferred } from './type-fixtures'

import { getDatabaseStatus, executeWorkbenchSql } from '../src/api/configuration.ts'
import {
  setSessionExpiredHandler,
} from '../src/api/sessionExpiry.ts'
import { resetDeviceContext, setDeviceCatalog } from '../src/api/deviceContext.ts'
import { reportCache } from '../src/api/reportCache.ts'
import { session } from '../src/state/session.ts'
import { installSessionExpiryRedirect } from '../src/state/sessionExpiry.ts'

const originalFetch = globalThis.fetch
let restoreHandler = () => {}

function errorResponse(message: string, { sessionExpired = false } = {}) {
  return Response.json({ detail: message }, { status: 401,
    headers: sessionExpired ? { 'X-Session-Expired': '1' } : {} })
}

const admin = { user_id: 'admin-1', role: 'admin' as const, username: 'admin', display_name: 'Admin', active: true }

beforeEach(() => {
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '测试切割线', type_name: '切割', enabled: true,
    source_key: 'test-source', home_path: '/admin/home', capabilities: ['reports', 'dispatch', 'alarms', 'settings'],
  }] })
})

afterEach(() => {
  resetDeviceContext()
  restoreHandler()
  restoreHandler = () => {}
  globalThis.fetch = originalFetch
  reportCache.clear()
  session.user = null
  session.systemInfo = null
  session.error = ''
  session.ready = true
})

test('concurrent expired-session responses trigger one global recovery', async () => {
  const gate = deferred<void>()
  let handled = 0
  restoreHandler = setSessionExpiredHandler(() => {
    handled += 1
    return gate.promise
  })
  globalThis.fetch = async () => errorResponse('请先登录', { sessionExpired: true })

  const requests = Promise.allSettled([getDatabaseStatus(), getDatabaseStatus()])
  await new Promise((resolve) => setImmediate(resolve))

  assert.equal(handled, 1)
  gate.resolve()
  const results = await requests
  for (const result of results) {
    assert.equal(result.status, 'rejected')
    assert.equal(result.reason.message, '请先登录')
  }
})

test('ordinary 401 errors do not discard the signed-in session', async () => {
  let handled = 0
  restoreHandler = setSessionExpiredHandler(() => { handled += 1 })
  session.user = admin
  const signedIn = session.user
  let calls = 0
  globalThis.fetch = async url => {
    calls++
    assert.equal(new URL(String(url), 'http://localhost').searchParams.get('device_id'), 'Cutter01')
    return errorResponse('SQL 工作台管理员令牌无效')
  }

  await assert.rejects(
    executeWorkbenchSql({ sql: 'SELECT 1', maxRows: 1, token: 'wrong' }),
    /SQL 工作台管理员令牌无效/,
  )
  assert.equal(calls, 1)
  assert.equal(handled, 0)
  assert.equal(session.user, signedIn)
})

test('expired sessions clear account data and redirect back through login', async () => {
  session.user = admin
  session.systemInfo = { version: 'stale', status: 'ok', background_ready: true, background_status: 'running',
    workers: {}, demo_mode: false, data_source_mode: 'sqlserver', data_source_name: 'fixture' }
  session.error = 'stale error'
  await reportCache.read('account-data', async () => 'old account')

  const page = { render: () => null }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/admin/reports/equipment', name: 'equipment-report', component: page, meta: { role: 'admin' } },
    { path: '/login', name: 'login', component: page },
  ] })
  await router.push('/admin/reports/equipment?report_date=2026-09-22')
  const navigation = vi.spyOn(router, 'replace')
  restoreHandler = installSessionExpiryRedirect(router)

  globalThis.fetch = async () => errorResponse('请先登录', { sessionExpired: true })
  await assert.rejects(executeWorkbenchSql({ sql: 'SELECT 1', maxRows: 1, token: 'test' }), { status: 401, message: '请先登录' })

  assert.equal(session.user, null)
  assert.equal(session.systemInfo, null)
  assert.equal(session.error, '')
  assert.equal(session.ready, true)
  assert.deepEqual(navigation.mock.calls, [[{
    name: 'login',
    query: { redirect: '/admin/reports/equipment?report_date=2026-09-22' },
  }]])
  assert.equal(await reportCache.read('account-data', async () => 'new login'), 'new login')
})
