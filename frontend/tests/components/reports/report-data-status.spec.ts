// @vitest-environment jsdom

import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'

enableAutoUnmount(afterEach)

test('report refresh states show only the relevant action', async () => {
  const report = { line_id: 'line', report_type: 'report', data_version: 'version',
    data_as_of: '2026-11-19T02:21:57Z', refreshed_at: '2026-11-19T02:22:01Z',
    expires_at: '2026-11-19T02:32:01Z', source: 'snapshot', stale: false, refreshing: false, refresh_failed: false }
  const wrapper = mount(ReportDataStatus)
  for (const meta of [undefined, { report_data: report }]) {
    await wrapper.setProps({ meta })
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(wrapper.find('button').exists()).toBe(false)
  }
  for (const [changes, label] of [[{ stale: true }, '刷新'], [{ refreshing: true }, '刷新'],
    [{ stale: true, refreshing: true }, '刷新'],
    [{ refresh_failed: true, stale: true, refreshing: true }, '刷新'],
    [{ refresh_failed: true, stale: true }, '重试刷新']] as const) {
    await wrapper.setProps({ meta: { report_data: { ...report, ...changes } }, busy: true })
    expect(wrapper.find('time').exists()).toBe(false)
    expect(wrapper.get('[role="status"]').text()).toBe(label)
    expect(wrapper.get('button').element.disabled).toBe(true)
  }
  await wrapper.setProps({ meta: { report_data: { ...report, refresh_failed: true } }, busy: false })
  const retry = wrapper.get('button')
  expect(retry.text()).toBe('重试刷新')
  expect(retry.element.disabled).toBe(false)
  await retry.trigger('click')
  expect(wrapper.emitted('refresh')).toHaveLength(1)
})

test('snapshot feedback preserves the timestamp and keeps the header as the update entry', async () => {
  const report_data = { data_as_of: '2026-12-05T01:15:00Z', stale: true, refresh_failed: true }
  const wrapper = mount(ReportDataStatus, { props: { statusOnly: true, meta: { report_data } } })
  expect(wrapper.get('[role="status"]').text()).toBe('刷新失败 · 数据截至 2026年12月05日 09:15:00')
  expect(wrapper.find('button').exists()).toBe(false)
  await wrapper.setProps({ meta: { report_data: { ...report_data, refresh_failed: false } } })
  expect(wrapper.text()).toContain('显示上次数据')
  await wrapper.setProps({ meta: { report_data: { ...report_data, refresh_failed: false, stale: false } } })
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
  await wrapper.setProps({ showDataTime: true })
  expect(wrapper.get('[role="status"]').text()).toBe('数据截至 2026年12月05日 09:15:00')
})
