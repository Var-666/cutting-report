import assert from 'node:assert/strict'
import { afterEach, beforeEach, test, vi } from 'vitest'
import { createRouter, createMemoryHistory } from 'vue-router'
import { deferred } from '../../fixtures/requests'

import { getDatabaseStatus } from '@/api/configuration.ts'
import {
  setSessionExpiredHandler,
} from '@/api/sessionExpiry.ts'
import { resetAppState } from '../../fixtures/appState'
import { setDeviceCatalog } from '@/state/deviceContext.ts'
import { reportCache } from '@/api/reportCache.ts'
import { session } from '@/state/session.ts'
import { installSessionExpiryRedirect } from '@/state/sessionExpiry.ts'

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
  resetAppState()
  restoreHandler()
  restoreHandler = () => {}
  globalThis.fetch = originalFetch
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
    assert.equal(new URL(String(url), 'http://localhost').pathname, '/api/v1/database/status')
    return errorResponse('请求未通过认证')
  }

  await assert.rejects(
    getDatabaseStatus(),
    /请求未通过认证/,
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
  restoreHandler = installSessionExpiryRedirect(router)

  globalThis.fetch = async () => errorResponse('请先登录', { sessionExpired: true })
  await assert.rejects(getDatabaseStatus(), { status: 401, message: '请先登录' })

  assert.equal(session.user, null)
  assert.equal(session.systemInfo, null)
  assert.equal(session.error, '')
  assert.equal(session.ready, true)
  await vi.waitFor(() => assert.equal(router.currentRoute.value.name, 'login'))
  assert.equal(router.currentRoute.value.query.redirect, '/admin/reports/equipment?report_date=2026-09-22')
  assert.equal(await reportCache.read('account-data', async () => 'new login'), 'new login')
})

test('empty expired 401 still notifies the session handler', async () => {
  const expired = vi.fn()
  restoreHandler = setSessionExpiredHandler(expired)
  globalThis.fetch = async () => new Response(null, { status: 401, headers: { 'X-Session-Expired': '1' } })
  await assert.rejects(getDatabaseStatus(), { status: 401 })
  assert.equal(expired.mock.calls.length, 1)
})

test('HTML gateway errors retain retry metadata without displaying the body', async () => {
  globalThis.fetch = async () => new Response('<html>proxy</html>', {
    status: 503, headers: { 'Retry-After': '3', 'X-Workload-Error': 'QUEUE_FULL' },
  })
  await assert.rejects(getDatabaseStatus(), {
    status: 503, code: 'QUEUE_FULL', retryAfterMs: 3000, message: '服务器返回了无法识别的响应',
  })
})
