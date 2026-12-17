// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test } from 'vitest'
import { h } from 'vue'
import AutomationDeliveryTable from '@/components/automation/AutomationDeliveryTable.vue'
import AutomationRecipientTags from '@/components/automation/AutomationRecipientTags.vue'
import AutomationRunProgress from '@/components/automation/AutomationRunProgress.vue'
import AutomationScheduleCards from '@/components/automation/AutomationScheduleCards.vue'
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import { renderComponent } from '../../fixtures/vue-component-helpers.mjs'

function rendered(html: string) {
  return new DOMParser().parseFromString(html, 'text/html').body
}

test('execution progress renders stages, terminal errors and safe text without estimated percentages', async () => {
  for (const [status, label] of [['submitting', '正在提交任务'], ['queued', '等待后台准备报表'],
    ['generating', '正在生成报表'], ['sending', '正在发送邮件'], ['sent', 'SMTP 已接收'],
    ['failed', '执行失败'], ['unknown', '发送结果待核对'], ['cancelled', '已取消发送']]) {
    const html = await renderComponent(AutomationRunProgress, {
      execution: { schedule_name: '<script>日报</script>', schedule_id: 'saved', status, last_error: '错误说明' },
    })
    const body = rendered(html)
    const progress = body.querySelector('section')
    assert.ok(progress, status)
    const active = ['submitting', 'queued', 'generating', 'sending'].includes(status)
    assert.equal(progress.getAttribute('aria-busy'), String(active), status)
    assert.ok(progress.querySelector('[role="status"]')?.textContent?.includes(label), status)
    if (active) {
      assert.ok(html.includes('提交任务') && html.includes('生成报表') && html.includes('发送邮件'))
    }
    assert.ok(html.includes('&lt;script&gt;日报&lt;/script&gt;'))
    assert.equal(progress.querySelector('[role="alert"]')?.textContent, '错误说明')
    assert.doesNotMatch(progress.textContent ?? '', /\d+(?:\.\d+)?%/)
  }
})

test('automation schedule cards show task details and cancellation for its run', async () => {
  const schedule = { schedule_id: 'schedule', enabled: true, name: '每日车间', device_id: 'Cutter01', report_type: 'workshop', frequency: 'daily', run_time: '18:00', recipients: ['one@example.com'], sent_count: 12, failed_count: 1 }
  const html = await renderComponent(AutomationScheduleCards, {
    schedules: [schedule], runningScheduleIds: ['schedule'], cancellableScheduleIds: ['schedule'],
    executions: { schedule: { schedule_id: 'schedule', schedule_name: schedule.name, status: 'generating' } },
    reportLabels: { workshop: '车间报表' }, scheduleLabels: {},
  })
  for (const value of ['每日车间', '20KW切割机', '每日 18:00', '执行中', '取消发送', '编辑', '暂停', 'aria-label="删除 每日车间"']) assert.ok(html.includes(value))
  assert.doesNotMatch(html, /<table/)
  const paused = await renderComponent(AutomationScheduleCards, {
    schedules: [{ ...schedule, enabled: false, next_run_at: '2026-11-20T18:00:00+08:00' }], reportLabels: { workshop: '车间报表' }, scheduleLabels: {},
  })
  const card = rendered(paused).querySelector('article[aria-label="每日车间"]')
  assert.ok(card)
  assert.equal(card.querySelector('.card-state')?.textContent, '暂停')
  assert.ok([...card.querySelectorAll('button')].some(button => button.textContent?.trim() === '恢复'))
  assert.equal(card.querySelector('time'), null)
  assert.ok(!card.textContent?.includes('已暂停'))
})

test('automation recipients appear once and keep accepted recipients after partial refusal', async () => {
  const delivery = { delivery_id: 'd1', schedule_name: '日报', subject: '自定义主题', recipients: ['retry@example.com'],
    recipient_results: { 'accepted@example.com': { status: 'accepted' }, 'retry@example.com': { status: 'refused', code: 450 } }, status: 'failed' }
  const html = await renderComponent(AutomationDeliveryTable, {
    deliveries: [delivery],
    deliveryTotal: 1, deliveryPage: 1, deliveryLoading: false, paginate: true, deliveryLabels: { failed: '发送失败' },
  })
  assert.ok(html.includes('查看全部 2 位收件人'))
  const expanded = rendered(await renderComponent(AutomationRecipientTags, { delivery }))
  const tags = [...expanded.querySelectorAll('[aria-label="收件人"] [title]')]
  assert.equal(tags.length, 2)
  const accepted = tags.find(tag => tag.getAttribute('title') === 'accepted@example.com')
  assert.equal(accepted?.textContent?.trim(), 'accepted@example.com')
  const retry = tags.find(tag => tag.querySelector('.recipient-address')?.textContent === 'retry@example.com')
  assert.ok(retry)
  assert.ok(retry.getAttribute('title')?.includes('服务器拒收 450') || retry.getAttribute('aria-label')?.includes('服务器拒收 450'))
  assert.ok(html.includes('title="自定义主题"'))
  assert.ok(![...rendered(html).querySelectorAll('small')].some(label => label.textContent === '自定义主题'))
})

test('management heading renders an accessible title and optional controls', async () => {
  const props = { title: '数据库配置' }
  const html = await renderComponent(ManagementPageHero, props, { actions: () => h('button', '刷新连接状态') })
  const body = rendered(html)
  assert.equal(body.querySelector('h1')?.textContent, '数据库配置')
  assert.equal(body.querySelector('button')?.textContent, '刷新连接状态')
  assert.equal(rendered(await renderComponent(ManagementPageHero, props)).querySelector('button'), null)
})
