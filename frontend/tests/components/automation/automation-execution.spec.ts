// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { flushPromises as flushAutomation } from '@vue/test-utils'
import { test, vi } from 'vitest'
import { mountAutomation, schedule } from './automation-test-fixtures'
import { deferred } from '../../fixtures/type-fixtures'
import type { ScheduledRun } from '@/api/generated/types.gen'

test('run now immediately shows submission, blocks duplicate clicks and follows this run until sent', async () => {
  const submission = deferred<Partial<ScheduledRun>>()
  let stage = 'generating'
  const { state, calls, poll } = await mountAutomation({
    run: () => submission.promise,
    readRun: async id => ({ run_id: id, status: stage }),
  })
  const item = schedule()
  const pending = state.runNow(item)
  assert.equal(state.executions.saved?.status, 'submitting')
  assert.deepEqual(state.runningScheduleIds.value, ['saved'])
  await state.runNow(item)
  assert.deepEqual(calls.actions, ['run'])
  submission.resolve({ run_id: 'exact-run', status: 'queued' })
  await pending
  for (const status of ['generating', 'email_pending', 'sending', 'retry_wait', 'sent']) {
    stage = status
    await poll()
    assert.equal(state.executions.saved?.status, status)
    assert.equal(calls.runReads.at(-1)?.id, 'exact-run')
  }
  assert.deepEqual(state.runningScheduleIds.value, [])
  assert.equal(vi.getTimerCount(), 0)
})

test('run progress keeps concurrent schedules isolated and stops on failure or unknown result', async () => {
  const { state, poll } = await mountAutomation({
    readRun: async id => ({ status: id === 'run-first' ? 'failed' : 'unknown', last_error: `${id} error`, schedule_id: null }),
  })
  await state.runNow(schedule({ schedule_id: 'first' }))
  await state.runNow(schedule({ schedule_id: 'second', name: '月报' }))
  assert.deepEqual(state.runningScheduleIds.value, ['first', 'second'])
  await poll()
  assert.equal(state.executions.first?.status, 'failed')
  assert.equal(state.executions.second?.status, 'unknown')
  assert.equal(state.executions.first?.last_error, 'run-first error')
  assert.equal(state.executions.second?.schedule_id, 'second')
  assert.deepEqual(state.runningScheduleIds.value, [])
  assert.equal(vi.getTimerCount(), 0)
})

test('progress read failures keep the run active and recover without resubmitting', async () => {
  let fail = true
  const { state, calls, poll } = await mountAutomation({
    readRun: async () => { if (fail) throw new Error('offline'); return { status: 'sent' } },
  })
  await state.runNow(schedule())
  await poll()
  assert.ok(state.executions.saved?.monitoring_error?.includes('offline'))
  assert.deepEqual(state.runningScheduleIds.value, ['saved'])
  fail = false
  await poll()
  assert.equal(state.executions.saved?.status, 'sent')
  assert.equal(state.executions.saved?.monitoring_error, '')
  assert.deepEqual(calls.actions, ['run'])
})

test('submission errors are visible locally and do not start polling or retry the POST', async () => {
  const { state, calls } = await mountAutomation({ run: async () => { throw new Error('unavailable') } })
  await state.runNow(schedule())
  assert.equal(state.executions.saved?.status, 'submission_failed')
  assert.ok(state.executions.saved?.last_error?.includes('提交未确认：unavailable'))
  assert.deepEqual(state.runningScheduleIds.value, [])
  assert.equal(vi.getTimerCount(), 0)
  assert.deepEqual(calls.actions, ['run'])
})

test('leaving cancels progress reads, returning resumes and unmount ignores late responses', async () => {
  const reads: { signal: AbortSignal; resolve: (result: Partial<ScheduledRun>) => void }[] = []
  const { state, calls, poll, pause, resume, unmount } = await mountAutomation({
    readRun: (id, options) => new Promise(resolve => reads.push({ resolve, signal: options.signal })),
  })
  await state.runNow(schedule())
  await poll()
  await pause()
  assert.equal(reads[0].signal.aborted, true)
  assert.equal(vi.getTimerCount(), 0)
  await resume()
  await poll()
  reads[0].resolve({ status: 'failed' })
  await flushAutomation()
  assert.equal(state.executions.saved?.status, 'queued')
  unmount()
  assert.equal(reads[1].signal.aborted, true)
  reads[1].resolve({ status: 'sent' })
  await flushAutomation()
  assert.equal(state.executions.saved?.status, 'queued')
  assert.equal(vi.getTimerCount(), 0)
  assert.equal(calls.runReads.length, 2)
})

test('restored manual runs can stop sending and ignore an aborted late progress read', async () => {
  const read = deferred<Partial<ScheduledRun>>()
  const { state, calls, poll } = await mountAutomation({
    scheduleItems: [schedule({ active_manual_run_id: 'manual-1', active_manual_run_status: 'generating' })],
    readRun: () => read.promise,
  })
  assert.deepEqual(state.cancellableScheduleIds.value, ['saved'])
  await poll()
  const execution = state.executions.saved
  assert.ok(execution)
  await state.cancelExecution(execution)
  assert.deepEqual(calls.actions, ['cancel:manual-1'])
  assert.equal(calls.runReads[0].signal.aborted, true)
  read.resolve({ status: 'sending' })
  await flushAutomation()
  assert.equal(state.executions.saved?.status, 'cancelled')
  assert.equal(state.runningScheduleIds.value.length, 0)
  assert.equal(vi.getTimerCount(), 0)
})
