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

async function openLogin(location: string) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/login', component: LoginView }] })
  await router.push(location)
  return mount(LoginView, { global: { plugins: [router] } })
}

test('SSO failure keeps the password form and displays the route error', async () => {
  const login = await openLogin('/login?sso_error=account')
  assert.equal(login.findAll('button').length, 1)
  assert.equal(login.get<HTMLInputElement>('input[name="username"]').element.required, true)
  assert.equal(login.get<HTMLInputElement>('input[name="password"]').element.required, true)
  assert.equal(login.get('[role="alert"]').text(), '认证身份未关联有效的本站账号，请联系管理员核实。')
  await login.vm.$router.replace('/login?sso_error=constructor')
  assert.equal(login.get('[role="alert"]').text(), '统一登录失败，请重新登录。')
})

test('ordinary login, HR login and bootstrap retain their labels', async () => {
  const login = await openLogin('/login?sso_error=unavailable')
  const usernameLabel = () => login.get('label:has(input[name="username"]) > span').text()
  const password = () => login.get<HTMLInputElement>('input[name="password"]').element
  assert.equal(usernameLabel(), '管理员账号')
  assert.equal(password().autocomplete, 'current-password')
  session.workerDatabaseAuthEnabled = true
  await login.vm.$nextTick()
  assert.equal(usernameLabel(), '集团工号 / 管理员账号')

  session.setupRequired = true
  await login.vm.$nextTick()
  assert.equal(login.get('h1').text(), '初始化管理员')
  assert.equal(usernameLabel(), '管理员账号')
  assert.equal(login.get('label:has(input[name="password"]) > span').text(), '密码（至少 8 位）')
  assert.equal(password().autocomplete, 'new-password')
  assert.equal(login.get<HTMLInputElement>('input[name="display_name"]').element.required, true)
  assert.equal(login.get('button[type="submit"]').text(), '创建并登录')
  assert.equal(login.find('[role="alert"]').exists(), false)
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
