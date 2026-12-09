// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test, vi } from 'vitest'
import { mountAutomation, schedule, json } from './automation-test-fixtures'
import { onTestFinished } from 'vitest'
import { effectScope, ref } from 'vue'
import { useAutomationConfiguration } from '../src/composables/useAutomationConfiguration'
import type { AutomationConfigurationRequestWritable, SchedulePayload } from '../src/api/generated/types.gen'

test('recipient tags normalize pasted addresses, deduplicate, remove and save an unfinished entry', async () => {
  const { state, calls } = await mountAutomation()
  state.recipientInputVisible.value = true
  state.recipientDraft.value = ' ONE@example.com，two@example.com;one@example.com；three@example.com '
  assert.equal(state.addRecipient(), true)
  assert.deepEqual(state.form.recipients, ['one@example.com', 'two@example.com', 'three@example.com'])
  assert.equal(state.recipientDraft.value, '')
  assert.equal(state.recipientInputVisible.value, false)
  assert.equal(state.hasUnsavedChanges.value, true)
  state.removeRecipient('two@example.com')
  state.recipientDraft.value = 'four@example.com'
  await state.submit()
  assert.deepEqual(calls.savedSchedules[0].body.recipients, ['one@example.com', 'three@example.com', 'four@example.com'])
  assert.deepEqual(state.form.recipients, [])
})

test('empty, invalid and oversized recipient lists block saving without losing the draft', async () => {
  const { state, calls } = await mountAutomation()
  await state.submit()
  assert.equal(state.recipientError.value, '至少添加一个收件人')
  assert.equal(state.recipientInputVisible.value, true)
  for (const value of ['not-an-email', 'one@example.com two@example.com', 'a@@example.com', 'one@example.com，invalid', `${'a'.repeat(310)}@example.com`]) {
    state.recipientDraft.value = value
    await state.submit()
    assert.equal(state.recipientError.value, '请输入有效的邮箱地址')
    assert.equal(state.recipientDraft.value, value)
    assert.deepEqual(state.form.recipients, [])
  }
  state.form.recipients = Array.from({ length: 20 }, (_, i) => `user${i}@example.com`)
  state.recipientDraft.value = 'extra@example.com'
  await state.submit()
  assert.equal(state.recipientError.value, '最多添加 20 个收件人')
  assert.equal(state.form.recipients.length, 20)
  assert.equal(calls.savedSchedules.length, 0)
  state.recipientDraft.value = 'USER0@example.com'
  assert.equal(state.addRecipient(), true, 'an existing address does not exceed the limit')
})

test('editing and resetting recipients clear drafts and do not mutate saved schedules', async () => {
  const { state } = await mountAutomation()
  const saved = schedule({ recipients: ['one@example.com', 'two@example.com'] })
  state.recipientDraft.value = 'unfinished'
  state.editSchedule(saved)
  assert.deepEqual(state.form.recipients, saved.recipients)
  assert.equal(state.recipientDraft.value, '')
  state.removeRecipient('one@example.com')
  assert.deepEqual(saved.recipients, ['one@example.com', 'two@example.com'])
  state.recipientDraft.value = 'cancel@example.com'
  state.cancelRecipientInput()
  assert.equal(state.recipientDraft.value, '')
  assert.deepEqual(state.form.recipients, ['two@example.com'])
  state.resetForm()
  assert.deepEqual(state.form.recipients, [])
  assert.equal(state.recipientError.value, '')
})

test('automation configuration keeps TLS modes exclusive and preserves empty-password save semantics', async () => {
  const saved: AutomationConfigurationRequestWritable[] = []
  const hasUnsavedChanges = ref(true)
  let refreshed = 0
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    assert.equal(url, '/api/v1/automation/configuration')
    if (init?.method === 'PUT') {
      saved.push(JSON.parse(String(init.body)))
      return json({ message: '已保存' })
    }
    return json({ smtp_password_configured: true, smtp_password: 'ignored-test-placeholder' })
  })
  const scope = effectScope()
  const state = scope.run(() => useAutomationConfiguration({ hasUnsavedChanges, refresh: async () => { refreshed++ } }))
  onTestFinished(() => scope.stop())
  assert.ok(state)
  await state.loadConfiguration()
  assert.equal(state.configuration.smtp_password, '')
  assert.equal(state.configuration.smtp_password_configured, true)
  assert.equal(hasUnsavedChanges.value, false)
  state.configuration.smtp_use_ssl = true
  state.selectSsl()
  assert.equal(state.configuration.smtp_use_tls, false)
  state.configuration.smtp_use_tls = true
  state.selectTls()
  assert.equal(state.configuration.smtp_use_ssl, false)
  await state.submitConfiguration()
  assert.equal(saved[0].smtp_password, null)
  state.configuration.smtp_password = 'new-test-password'
  await state.submitConfiguration()
  assert.equal(saved[1].smtp_password, 'new-test-password')
  assert.equal(state.configuration.smtp_password, '')
  assert.equal(refreshed, 2)
})


test.each([['leadership', 'current_month'], ['leadership', 'previous_month'], ['workshop', 'current_day'], ['equipment', 'previous_day']] as const)(
  'editing the name of a %s schedule preserves its %s period', async (reportType, reportPeriod) => {
    const { state, calls } = await mountAutomation()
    const saved = {
      schedule_id: 'schedule-1', device_id: 'Cutter02', name: 'Saved plan', report_type: reportType,
      report_period: reportPeriod, frequency: 'weekly', run_time: '16:30', weekday: 2, month_day: null,
      recipients: ['worker@example.com'], subject_template: '{report_name}', chart_type: 'line',
      attach_report: true, max_attempts: 3, enabled: true,
    } satisfies SchedulePayload & { schedule_id: string }
    state.form.report_type = reportType === 'leadership' ? 'workshop' : 'leadership'
    state.editSchedule(schedule(saved))
    assert.equal(state.form.report_period, reportPeriod)
    state.form.name = 'Renamed plan'
    await state.submit()
    const { schedule_id: id, ...payload } = saved
    assert.deepEqual(calls.savedSchedules, [{ id, body: { ...payload, name: 'Renamed plan' } }])
  },
)

test('changing the schedule type resets only incompatible periods', async () => {
  const { state } = await mountAutomation()
  for (const [type, current, expected] of [
    ['equipment', 'current_day', 'current_day'], ['workshop', 'previous_day', 'previous_day'],
    ['leadership', 'current_month', 'current_month'], ['leadership', 'previous_month', 'previous_month'],
    ['leadership', 'current_day', 'previous_month'], ['workshop', 'current_month', 'previous_day'],
  ] as const) {
    state.hasUnsavedChanges.value = false
    state.form.report_period = current
    state.reportType.value = type
    assert.equal(state.form.report_type, type)
    assert.equal(state.form.report_period, expected)
    assert.equal(state.hasUnsavedChanges.value, true)
  }
})

test('production layout is saved with the comprehensive query window', async () => {
  const { state, calls } = await mountAutomation()
  state.reportType.value = 'comprehensive'
  state.form.device_id = 'Cutter01'
  state.form.recipients = ['manager@example.com']
  state.form.query_window.layout = 'production'
  await state.submit()
  assert.equal(calls.savedSchedules[0].body.report_period, 'custom_time')
  assert.equal(calls.savedSchedules[0].body.query_window?.layout, 'production')

  state.editSchedule(schedule({ ...calls.savedSchedules[0].body, schedule_id: 'saved-plan' }))
  assert.equal(state.form.query_window.layout, 'production')
  state.reportType.value = 'workshop'
  await state.submit()
  assert.equal(calls.savedSchedules[1].body.query_window, undefined)
})
