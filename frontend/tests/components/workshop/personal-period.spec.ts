// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { resetAppState } from '../../fixtures/appState'
import { setDeviceCatalog } from '@/state/deviceContext'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import MyConfirmedTasksPanel from '@/components/workshop/MyConfirmedTasksPanel.vue'
import { deferred } from '../../fixtures/requests'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.useRealTimers()
  resetAppState()
})

async function choose(label: string) {
  await flushPromises()
  const buttons = document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')
  const target = Array.from(buttons).find(button => button.textContent?.trim() === label)
  if (!target) throw new Error(`找不到区间操作 ${label}`)
  target.click()
  await flushPromises()
}

test('个人任务后台刷新保留区间草稿，应用后旧响应不能覆盖新任务', async () => {
  vi.setSystemTime(new Date('2026-09-30T01:00:00Z'))
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [{
    id: 'Cutter01', type: 'cutting', name: '切割线', type_name: '切割', source_key: 'production',
    enabled: true, capabilities: [], home_path: '/admin/cutting/home',
  }] })
  const periods: string[][] = []
  const pending = deferred<Response>()
  let signal: AbortSignal | null | undefined
  function tasks(start: string, program: string) {
    const task = { task_id: program, program_no: program, production_date: start, confirmed_at: '2026-09-30T09:00:00+08:00' }
    return Response.json({ success: true, data: {
      start_date: start, end_date: '2026-09-30', total: 1, page: 1, page_size: 10, items: [task],
    } })
  }
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/cancel')) return Response.json({})
    const start = url.searchParams.get('start_date') ?? ''
    periods.push([start, url.searchParams.get('end_date') ?? ''])
    if (periods.length === 2) {
      signal = options?.signal
      return pending.promise
    }
    return tasks(start, start === '2026-09-30' ? 'DAY-01' : 'WEEK-02')
  })
  const panel = mount(MyConfirmedTasksPanel, { attachTo: document.body, global: { components: { AppDatePicker } } })
  await flushPromises()
  expect(panel.text()).toContain('DAY-01')
  const trigger = panel.get('button[aria-haspopup="dialog"]')
  await trigger.trigger('click')
  await choose('最近 7 天')
  const refresh = panel.vm.refresh()
  await flushPromises()
  expect(trigger.attributes('aria-expanded')).toBe('true')
  expect(periods).toEqual([['2026-09-30', '2026-09-30'], ['2026-09-30', '2026-09-30']])
  await choose('应用')
  expect(signal?.aborted).toBe(true)
  expect(periods.at(-1)).toEqual(['2026-09-24', '2026-09-30'])
  pending.resolve(tasks('2026-09-30', 'LATE-03'))
  await refresh
  await flushPromises()
  expect(panel.get('li strong').text()).toBe('WEEK-02')
})
