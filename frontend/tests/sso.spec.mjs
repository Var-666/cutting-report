// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, test } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { loadSession, session } from '../src/state/session.ts'
import LoginView from '../src/views/LoginView.vue'

enableAutoUnmount(afterEach)

const originalFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = originalFetch
  Object.assign(session, { setupRequired: false, workerDatabaseAuthEnabled: false, ssoEnabled: false })
})

async function openLogin(location) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/login', component: LoginView }] })
  await router.push(location)
  return mount(LoginView, { global: { plugins: [router] } })
}

test('SSO failure keeps the password form and displays the route error', async () => {
  const login = await openLogin('/login?sso_error=account')
  assert.equal(login.findAll('button').length, 1)
  assert.ok(login.get('input[name="username"]').exists())
  assert.ok(login.get('input[name="password"]').exists())
  assert.match(login.get('[role="alert"]').text(), /认证身份未关联/)
  await login.vm.$router.replace('/login?sso_error=constructor')
  assert.match(login.get('[role="alert"]').text(), /统一登录失败/)
})

test('ordinary login, HR login and bootstrap retain their labels', async () => {
  const login = await openLogin('/login?sso_error=unavailable')
  assert.match(login.text(), /管理员账号/)
  assert.doesNotMatch(login.text(), /集团工号/)
  session.workerDatabaseAuthEnabled = true
  await login.vm.$nextTick()
  assert.match(login.text(), /集团工号 \/ 管理员账号/)
  assert.doesNotMatch(login.text(), /公司工号/)

  session.setupRequired = true
  await login.vm.$nextTick()
  assert.match(login.text(), /初始化管理员/)
  assert.match(login.text(), /密码（至少 8 位）/)
  assert.match(login.text(), /创建并登录/)
  assert.doesNotMatch(login.text(), /集团工号|统一认证服务暂时不可用/)
})

test('session consumes the server SSO flag and clears it when disabled', async () => {
  for (const enabled of [true, false]) {
    globalThis.fetch = async url => Response.json({
      success: true,
      data: String(url).includes('/auth/status')
        ? { setup_required: false, worker_database_auth_enabled: false, sso_enabled: enabled, authenticated: false, user: null }
        : {},
    })
    await loadSession({ force: true })
    assert.equal(session.ssoEnabled, enabled)
    assert.equal(session.user, null)
  }
})
