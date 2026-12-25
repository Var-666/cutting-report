// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import AutomationTimelineCard from '@/components/automation/AutomationTimelineCard.vue'
import AutomationScheduleCards from '@/components/automation/AutomationScheduleCards.vue'
import AutomationDeliveryTable from '@/components/automation/AutomationDeliveryTable.vue'
import type { AutomationSchedule, AutomationStatus, EmailDelivery } from '@/types/automation'

enableAutoUnmount(afterEach)

const baseSchedule: AutomationSchedule = {
  schedule_id: 's-daily',
  device_id: 'Cutter01',
  name: '切割生产日报',
  report_type: 'workshop',
  frequency: 'daily',
  run_time: '07:30',
  weekday: null,
  month_day: null,
  report_period: 'previous_day',
  query_window: null,
  chart_type: 'bar_line',
  recipients: ['li@example.com', 'chen@example.com', 'wang@example.com', 'zhao@example.com'],
  subject_template: '{report_name}',
  message_body: '',
  attach_report: true,
  enabled: true,
  max_attempts: 3,
  next_run_at: '2026-12-22T07:30:00+08:00',
  last_run_at: null,
  last_status: 'sent',
  sent_count: 12,
  failed_count: 1,
  created_at: '2026-12-01T00:00:00+08:00',
  updated_at: '2026-12-20T07:30:00+08:00',
  created_by_id: 'admin-1',
  created_by_name: '管理员',
}

const status: AutomationStatus = {
  automation_enabled: true,
  smtp: { enabled: true, configured: true, host: 'mail.example.com', port: 587, from_email: 'bot@example.com', use_tls: true, use_ssl: false },
  summary: { schedule_total: 2, schedule_enabled: 1, delivery_total: 13, delivery_sent: 12, delivery_pending: 0, delivery_failed: 1, delivery_unknown: 1 },
}

const baseDelivery: EmailDelivery = {
  delivery_id: 'd-fail',
  run_id: 'r1',
  report_id: 'rep1',
  schedule_name: '切割生产日报',
  report_type: 'workshop',
  recipients: ['li@example.com'],
  recipient_results: {},
  subject: '日报',
  status: 'failed',
  attempt_count: 3,
  max_attempts: 3,
  next_attempt_at: '2026-12-20T07:40:00+08:00',
  message_id: null,
  report_date: '2026-12-20',
  query_start: null,
  query_end: null,
  trigger_type: 'schedule',
  filename: 'report.html',
  relative_path: 'reports/report.html',
  generated_at: '2026-12-20T07:30:00+08:00',
  last_error: '550 不可达',
  sent_at: null,
  created_at: '2026-12-20T07:30:00+08:00',
  updated_at: '2026-12-20T07:35:00+08:00',
}

const deliveries: EmailDelivery[] = [
  baseDelivery,
  {
    ...baseDelivery,
    delivery_id: 'd-unknown',
    run_id: 'r2',
    report_id: 'rep2',
    recipients: ['chen@example.com'],
    status: 'unknown',
    report_date: '2026-12-21',
    last_error: '超时',
    created_at: '2026-12-21T07:30:00+08:00',
    updated_at: '2026-12-21T07:35:00+08:00',
  },
]

test('时间轴按真实 HH:MM 坐标定位泳道并支持联动聚焦', async () => {
  const paused: AutomationSchedule = { ...baseSchedule, schedule_id: 's-paused', name: '夜班备忘', run_time: '12:00', enabled: false }
  const wrapper = mount(AutomationTimelineCard, { props: { schedules: [paused, baseSchedule], status } })
  const lanes = wrapper.findAll('[data-slot="timeline-lane"]')
  expect(lanes).toHaveLength(2)
  expect(lanes[0]!.find('.lane-pill').attributes('style')).toContain('31.25%')
  expect(lanes[1]!.find('.lane-pill').attributes('style')).toContain('50%')
  expect(wrapper.text()).toContain('1 / 2')
  expect(wrapper.text()).toContain('12 封')
  await lanes[0]!.trigger('mouseenter')
  await lanes[0]!.trigger('mouseleave')
  expect(wrapper.emitted('highlight')).toEqual([['s-daily'], ['']])
  expect(wrapper.emitted('focus')).toBeUndefined()
  await lanes[0]!.trigger('click')
  expect(wrapper.emitted('focus')).toEqual([['s-daily']])
})

test('定时任务卡片拨动开关与发送按钮按契约触发', async () => {
  const wrapper = mount(AutomationScheduleCards, {
    props: {
      schedules: [baseSchedule],
      reportLabels: { workshop: '车间报表' },
      scheduleLabels: { sent: 'SMTP 已接收' },
    },
  })
  expect(wrapper.text()).toContain('07')
  expect(wrapper.text()).toContain('30')
  expect(wrapper.text()).toContain('下次 12/22')
  expect(wrapper.text()).toContain('4 人')
  expect(wrapper.text()).toContain('12 已接收')
  expect(wrapper.text()).toContain('1 失败')
  await wrapper.get('[role="switch"]').trigger('click')
  expect(wrapper.emitted('toggle')?.[0]?.[0]).toEqual(baseSchedule)
  await wrapper.get('.card-actions button[aria-haspopup="dialog"]').trigger('click')
  expect(wrapper.emitted('run')?.[0]?.[0]).toEqual(baseSchedule)
})

test('发送记录表移除操作列，异常状态标签仍可触发重发和核对', async () => {
  const wrapper = mount(AutomationDeliveryTable, {
    props: {
      deliveries,
      deliveryTotal: 2,
      deliveryPage: 1,
      deliveryLoading: false,
      paginate: false,
      deliveryLabels: { failed: '发送失败', unknown: '结果待核对' },
    },
  })
  const headers = wrapper.findAll('th').map(th => th.text())
  expect(headers).toHaveLength(7)
  expect(headers).not.toContain('操作')
  await wrapper.get('button[aria-label="重新发送：切割生产日报"]').trigger('click')
  expect(wrapper.emitted('retry')?.[0]?.[0]).toEqual(deliveries[0])
  await wrapper.get('button[aria-label="核对结果：切割生产日报"]').trigger('click')
  expect(wrapper.emitted('open')).toEqual([[deliveries[1]]])
  await wrapper.setProps({ retryBlocked: true })
  const retry = wrapper.get('button[aria-label="重新发送：切割生产日报"]')
  expect(retry.attributes('disabled')).toBeDefined()
  await retry.trigger('click')
  expect(wrapper.emitted('retry')).toEqual([[deliveries[0]]])
  await wrapper.setProps({ deliveries: [{ ...deliveries[0], status: 'sent' }], retryBlocked: false })
  expect(wrapper.find('tbody button[aria-label^="重新发送"]').exists()).toBe(false)
})
