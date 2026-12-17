// @vitest-environment jsdom
import { mount, flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import OperationsNotice from '@/components/operations/OperationsNotice.vue'
import { deferred } from '../../fixtures/type-fixtures'

test('hiding the tab aborts polling and a failed resume retains the confirmed notice', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  const pending = deferred<Response>()
  const reads: (AbortSignal | null | undefined)[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    if (String(url).endsWith('/cancel')) return Response.json({})
    reads.push(init?.signal)
    if (reads.length === 1) return Response.json({ success: true, data: true })
    if (reads.length === 2) return pending.promise
    return Response.json({ detail: 'offline' }, { status: 503 })
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: OperationsNotice }] })
  const wrapper = mount(OperationsNotice, { global: { plugins: [router], stubs: { AppIcon: true } } })
  try {
    await flushPromises()
    expect(wrapper.find('button').exists()).toBe(true)
    await vi.advanceTimersByTimeAsync(60_000)
    visibility.mockReturnValue('hidden')
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(reads[1]?.aborted).toBe(true)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(reads).toHaveLength(2)
    visibility.mockReturnValue('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(reads).toHaveLength(3)
    expect(wrapper.find('button').exists()).toBe(true)
  } finally {
    wrapper.unmount()
    pending.resolve(Response.json({ success: true, data: false }))
    vi.useRealTimers()
  }
})
