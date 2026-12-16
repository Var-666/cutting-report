import assert from 'node:assert/strict'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, vi } from 'vitest'
import { h, KeepAlive, onBeforeUnmount, ref } from 'vue'
import { useAutomationDeliveries } from '../src/composables/useAutomationDeliveries'
import { useAutomationSchedules } from '../src/composables/useAutomationSchedules'
import type { ConfirmOptions } from '../src/composables/useConfirm'
import type { AutomationSchedule, EmailDelivery, SchedulePayload } from '../src/types/automation'
import type { ScheduledRun } from '../src/api/generated/types.gen'
import { deferred } from './type-fixtures'

enableAutoUnmount(afterEach)
afterEach(() => { vi.useRealTimers() })

const stamp = '2026-11-01T08:00:00+08:00'
export const json = (data: unknown) => Response.json({ success: true, data })

export function schedule(changes: Partial<AutomationSchedule> = {}): AutomationSchedule {
  return {
    schedule_id: 'saved', device_id: 'Cutter01', name: '日报', report_type: 'workshop',
    frequency: 'daily', run_time: '18:00', weekday: null, month_day: null,
    report_period: 'current_day', recipients: [], subject_template: '{report_name}',
    chart_type: 'bar_line', attach_report: true, max_attempts: 3, enabled: true,
    next_run_at: stamp, last_run_at: null, last_status: null,
    created_by_id: 'admin', created_by_name: '管理员', created_at: stamp, updated_at: stamp, ...changes,
  }
}

export function delivery(deliveryId: string, subject = ''): EmailDelivery {
  return {
    delivery_id: deliveryId, run_id: 'run-1', report_id: 'report-1', recipients: [],
    recipient_results: {}, subject, status: 'unknown', attempt_count: 1, max_attempts: 3,
    next_attempt_at: stamp, last_error: null, message_id: null, created_at: stamp, updated_at: stamp,
    sent_at: null, schedule_name: '日报', report_type: 'workshop', report_date: '2026-11-01',
    trigger_type: 'manual', filename: 'daily.html', relative_path: 'daily.html', generated_at: stamp,
  }
}

interface EmailRead {
  page: number
  pageSize: number
  search: string
  signal: AbortSignal
  resolve: (total?: number) => void
  reject: (error: unknown) => void
}

interface FixtureOptions {
  confirm?: (input: string | ConfirmOptions) => Promise<boolean>
  run?: (id: string) => Partial<ScheduledRun> | Promise<Partial<ScheduledRun>>
  readRun?: (id: string, options: { signal: AbortSignal }) => Partial<ScheduledRun> | Promise<Partial<ScheduledRun>>
  scheduleItems?: AutomationSchedule[]
}

export async function mountAutomation({ confirm = async () => true, run, readRun, scheduleItems = [] }: FixtureOptions = {}) {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const calls = {
    emails: [] as EmailRead[], actions: [] as string[], runReads: [] as { id: string; signal: AbortSignal }[],
    savedSchedules: [] as { body: SchedulePayload; id: string }[],
  }
  let held = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.startsWith('/api/v1/requests/') && url.pathname.endsWith('/cancel')) return json({})
    const path = url.pathname.replace('/api/v1/automation/', '')
    const [resource, id, action] = path.split('/')
    if (resource === 'deliveries') {
      if (action === 'resolutions') return json({ items: [] })
      const { signal } = init ?? {}
      assert.ok(signal)
      const page = Number(url.searchParams.get('page'))
      const pageSize = Number(url.searchParams.get('page_size'))
      const pending = deferred<Response>()
      const resolve = (total = 60) => pending.resolve(json({
        items: total ? [delivery(`page-${page}`)] : [], total, page, page_size: pageSize,
      }))
      calls.emails.push({ page, pageSize, search: url.searchParams.get('search') ?? '', signal, resolve, reject: pending.reject })
      if (!held) resolve()
      return pending.promise
    }
    if (resource === 'schedules' && action === 'run') {
      calls.actions.push('run')
      return json(run ? await run(id) : { schedule_id: id, run_id: `run-${id}`, status: 'queued' })
    }
    if (resource === 'schedules' && ['POST', 'PUT'].includes(init?.method ?? '')) {
      const body: SchedulePayload = JSON.parse(String(init?.body))
      calls.actions.push('save')
      calls.savedSchedules.push({ body, id: id ?? '' })
      return json(schedule({ ...body, schedule_id: id ?? 'new' }))
    }
    if (resource === 'runs' && action === 'cancel') {
      calls.actions.push(`cancel:${id}`)
      return json({ run_id: id, status: 'cancelled' })
    }
    if (resource === 'runs') {
      const { signal } = init ?? {}
      assert.ok(signal)
      calls.runReads.push({ id, signal })
      return json(readRun ? await readRun(id, { signal }) : { run_id: id, status: 'sent' })
    }
    throw new Error(`Unexpected request: ${url.pathname}`)
  })

  type State = ReturnType<typeof useAutomationSchedules> & ReturnType<typeof useAutomationDeliveries> & {
    error: ReturnType<typeof ref<string>>
    hasUnsavedChanges: ReturnType<typeof ref<boolean>>
  }
  const shown = ref(true)
  let state: State | undefined
  const page = { setup() {
    const hasUnsavedChanges = ref(false)
    const message = ref('')
    const error = ref('')
    let disposed = false
    const refresh = async () => { await currentDelivery.loadDeliveries() }
    const schedules = useAutomationSchedules({ message, error, hasUnsavedChanges, refresh, confirm })
    const currentDelivery = useAutomationDeliveries({ message, error, refresh, isDisposed: () => disposed, confirm })
    onBeforeUnmount(() => { disposed = true; currentDelivery.pauseDeliveries() })
    state = { ...schedules, ...currentDelivery, error, hasUnsavedChanges }
    schedules.restoreExecutions(scheduleItems)
    return () => null
  } }
  const wrapper = mount({ render: () => h(KeepAlive, {}, { default: () => shown.value ? h(page) : null }) })
  assert.ok(state)
  await state.loadDeliveries()
  return { state, calls, unmount: () => wrapper.unmount(), hold() { held = true },
    async pause() { shown.value = false; await flushPromises() },
    async resume() { shown.value = true; await flushPromises() },
    poll: () => vi.advanceTimersByTimeAsync(2000),
  }
}
