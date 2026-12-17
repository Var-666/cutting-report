// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDialogProvider } from 'naive-ui'
import { afterEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import MagicBoxSettings from '@/components/settings/MagicBoxSettings.vue'
import { queryClient } from '@/api/queryClient'
import { deferred } from '../../fixtures/type-fixtures'

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

test('import and edit the machine allowlist without returning saved credentials', async () => {
  const pending = deferred<Response>()
  const ready = { configured: true, can_import: false, revision: 2, gateway: 'http://box.test', machine_ips: ['10.0.0.1'] }
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(Response.json({ detail: 'Unavailable' }, { status: 503 }))
    .mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce(Response.json({ success: true, data: ready }))
    .mockResolvedValueOnce(Response.json({ success: true, data: { ...ready, revision: 3, machine_ips: ['10.0.0.3'] } }))
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: MagicBoxSettings }] })
  await router.push('/')
  const wrapper = mount({ render: () => h(NDialogProvider, {}, { default: () => h(RouterView) }) },
    { global: { plugins: [router] } })
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  await wrapper.get('button').trigger('click')
  expect(wrapper.get('section').attributes('aria-busy')).toBe('true')
  pending.resolve(Response.json({ success: true, data: { configured: false, can_import: true, revision: 1, gateway: '', machine_ips: [] } }))
  await flushPromises()
  const save = () => wrapper.get<HTMLButtonElement>('button[type="submit"]')
  expect(save().element.disabled).toBe(true)
  await wrapper.get('.import button').trigger('click')
  await flushPromises()
  expect(String(fetch.mock.calls[2][0])).toContain('/magic-box/import?revision=1')
  expect(fetch.mock.calls[2][1]?.method).toBe('POST')
  expect(wrapper.findAll<HTMLInputElement>('input[type="password"]').map(input => input.element.value)).toEqual(['', ''])
  const ips = wrapper.get<HTMLTextAreaElement>('textarea')
  expect(ips.element.value).toBe('10.0.0.1')
  await ips.setValue('10.0.0.1\n10.0.0.1')
  expect(save().element.disabled).toBe(true)
  await ips.setValue('10.0.0.3')
  expect(save().element.disabled).toBe(false)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(JSON.parse(String(fetch.mock.calls[3][1]?.body))).toEqual({
    gateway: ready.gateway, revision: 2, machine_ips: ['10.0.0.3'],
  })
  await wrapper.get('input[name="box_gateway"]').setValue('https://new.test')
  expect(save().element.disabled).toBe(true)
  await wrapper.get('input[name="box_token"]').setValue('new-token')
  await wrapper.get('input[name="box_secret"]').setValue('new-secret')
  expect(save().element.disabled).toBe(false)
  const submission = wrapper.get('form').trigger('submit')
  const [write] = queryClient.getMutationCache().getAll().filter(item => item.state.status === 'pending')
  expect(write.state.variables).toBe('save')
  expect(JSON.stringify(write.options.mutationKey)).not.toContain('new-secret')
  queryClient.clear()
  await submission
  await flushPromises()
  expect(fetch).toHaveBeenCalledTimes(4)
})
