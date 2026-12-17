// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDialogProvider } from 'naive-ui'
import { afterEach, expect, test, vi } from 'vitest'
import { h } from 'vue'
import type { DeliveryResolutionRequest, EmailDelivery, RecipientOutcome } from '@/types/automation'
import { deferred } from '../../fixtures/type-fixtures'
import AppSelect from '@/components/common/AppSelect.vue'
import EmailDeliveryResolution from '@/components/automation/EmailDeliveryResolution.vue'
import { setupSoybeanComponents } from '@/vendor/soybean-admin/components'

const addresses = ['a@example.com', 'b@example.com']
const timestamp = '2026-10-01T08:00:00+08:00'
const delivery: EmailDelivery = {
  delivery_id: 'd1', status: 'unknown', message_id: '<stable@host>',
  schedule_name: '日报', subject: '统计日报', recipients: addresses, recipient_results: {},
  run_id: 'r1', report_id: 'report-1', attempt_count: 1, max_attempts: 3, next_attempt_at: timestamp,
  last_error: null, created_at: timestamp, updated_at: timestamp, sent_at: null, report_type: 'workshop',
  report_date: '2026-10-01', trigger_type: 'scheduled', filename: 'report.html', relative_path: 'report.html',
  generated_at: timestamp,
}

enableAutoUnmount(afterEach)

type ResolutionFixture = {
  send?: () => Response | Promise<Response>
  read?: (signal: AbortSignal | null | undefined) => Response | Promise<Response>
  recipientResults?: EmailDelivery['recipient_results']
}

function mountResolution({ send = () => Response.json({ success: true, data: {} }),
  read = () => Response.json({ success: true, data: { items: [] } }), recipientResults = {} }: ResolutionFixture = {}) {
  const requests: DeliveryResolutionRequest[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    if (url.includes('/cancel')) return Response.json({})
    if (url.endsWith('/d1/resolutions')) return read(init?.signal)
    if (url.endsWith('/d1/resolve') && init?.method === 'POST') {
      const body = JSON.parse(String(init.body))
      requests.push(body)
      return send()
    }
    throw new Error(`Unexpected request ${url}`)
  })
  const wrapper = mount({
    render: () => h(NDialogProvider, {}, { default: () => h(EmailDeliveryResolution, {
      delivery: { ...delivery, recipient_results: recipientResults },
    }) }),
  }, {
    attachTo: document.body,
    global: { plugins: [{ install: setupSoybeanComponents }], components: { AppSelect } },
  })
  const panel = wrapper.getComponent(EmailDeliveryResolution)
  const field = () => panel.get<HTMLTextAreaElement>('textarea[name="verification_evidence"]')
  async function choose(address: string, outcome: RecipientOutcome) {
    const label = `${address} 接收结果`
    const select = wrapper.findAllComponents({ name: 'AppSelect' }).find(component =>
      component.find('[role="combobox"]').attributes('aria-label') === label)
    if (!select) throw new Error(`Missing recipient control ${address}`)
    select.vm.$emit('update:modelValue', outcome)
    await panel.vm.$nextTick()
  }
  return { wrapper, panel, requests, field, choose,
    submit: () => panel.get('form').trigger('submit'),
    button: () => panel.get<HTMLButtonElement>('button[type="submit"]'),
  }
}

test('verification requires every pending recipient and evidence and preserves the draft after an error', async () => {
  const page = mountResolution({ send: () => Response.json({ detail: '状态冲突' }, { status: 409 }) })
  await page.submit()
  await page.choose(addresses[0], 'accepted')
  await page.field().setValue(' 服务器日志编号 123 ')
  await page.submit()
  expect(page.button().element.disabled).toBe(true)
  expect(page.requests).toEqual([])
  await page.choose(addresses[1], 'not_accepted')
  expect(page.button().element.disabled).toBe(false)
  await page.submit()
  await flushPromises()
  expect(page.requests).toEqual([{ message_id: '<stable@host>', evidence_note: '服务器日志编号 123',
    outcomes: [{ recipient: addresses[0], outcome: 'accepted' }, { recipient: addresses[1], outcome: 'not_accepted' }],
  }])
  expect(page.field().element.value).toBe(' 服务器日志编号 123 ')
  expect(page.panel.get('[role="alert"]').text()).toContain('状态冲突')
  expect(page.panel.text()).toContain('服务器未接收')
  expect(page.panel.emitted('resolved')).toBeUndefined()
})

test('a pending verification saves once and leaves email retry as a separate action', async () => {
  const save = deferred<Response>()
  const page = mountResolution({ send: () => save.promise })
  await page.choose(addresses[0], 'accepted')
  await page.choose(addresses[1], 'not_accepted')
  await page.field().setValue('已核对 SMTP 日志')
  await page.submit()
  await page.submit()
  expect(page.requests).toHaveLength(1)
  expect(page.button().element.disabled).toBe(true)
  save.resolve(Response.json({ success: true, data: { resolved: true } }))
  await flushPromises()
  expect(page.panel.find('form').exists()).toBe(false)
  expect(page.panel.emitted('resolved')).toEqual([[]])
  expect(page.panel.get('[role="status"]').text()).toContain('手动重试')
  expect(page.requests).toHaveLength(1)
})

test('leaving aborts the audit request and suppresses a late save completion', async () => {
  const audit = deferred<Response>()
  const save = deferred<Response>()
  let signal: AbortSignal | null | undefined
  const page = mountResolution({
    read: value => { signal = value; return audit.promise },
    send: () => save.promise,
  })
  await page.choose(addresses[0], 'accepted')
  await page.choose(addresses[1], 'accepted')
  await page.field().setValue('已核对')
  await page.submit()
  expect(page.panel.text()).toContain('正在读取核对记录')
  page.wrapper.unmount()
  expect(signal?.aborted).toBe(true)
  audit.resolve(Response.json({ success: true, data: { items: [{ resolution_id: 'late' }] } }))
  save.resolve(Response.json({ success: true, data: { resolved: true } }))
  await flushPromises()
  expect(page.panel.emitted('resolved')).toBeUndefined()
})

test('accepted recipients stay outside the payload and an audit failure stays visible after save', async () => {
  const page = mountResolution({
    recipientResults: { [addresses[0]]: { status: 'accepted' } },
    read: () => Response.json({ detail: '审计暂时不可用' }, { status: 502 }),
  })
  await flushPromises()
  expect(page.panel.get('[role="alert"]').text()).toContain('审计暂时不可用')
  await page.choose(addresses[1], 'accepted')
  await page.field().setValue('服务器确认接收')
  await page.submit()
  await flushPromises()
  expect(page.requests[0].outcomes).toEqual([{ recipient: addresses[1], outcome: 'accepted' }])
  expect(page.panel.get('[role="status"]').text()).toContain('核对已保存')
  expect(page.panel.get('[role="alert"]').text()).toContain('审计暂时不可用')
})

test('saving while the initial audit is pending replaces that read with a fresh one', async () => {
  const audit = deferred<Response>()
  const signals: (AbortSignal | null | undefined)[] = []
  const page = mountResolution({
    read: signal => {
      signals.push(signal)
      return signals.length === 1 ? audit.promise : Response.json({ success: true, data: { items: [] } })
    },
  })
  await page.choose(addresses[0], 'accepted')
  await page.choose(addresses[1], 'accepted')
  await page.field().setValue('已核对')
  await page.submit()
  await flushPromises()
  expect(signals).toHaveLength(2)
  expect(signals[0]?.aborted).toBe(true)
  audit.resolve(Response.json({ success: true, data: { items: [{ resolution_id: 'old' }] } }))
  await flushPromises()
  expect(page.panel.findAll('article')).toHaveLength(0)
  expect(page.requests).toHaveLength(1)
})
