// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import type { ProfileCuttingReport } from '@/api/generated/types.gen'
import ProfileMachineTimeline from '@/components/profile-cutting/ProfileMachineTimeline.vue'

enableAutoUnmount(afterEach)

const day = '2026-12-23'
function report(asOf: string, end = '10:00:00') {
  return {
    start: day, end: day,
    meta: { report_data: { data_as_of: asOf } },
    last_sample: `${day}T${end}`,
    timeline: ['A', 'B'].map(device => ({
      device, state: 1, start: `${day}T05:00:00`, end: `${day}T${end}`,
    })),
    summary: { activity: {
      utilization: 1, expected_seconds: 72000, observed_seconds: 36000,
      running: 36000, stopped: 0, idle: 0, powered: 0, paused: 0, alarm: 0,
    } },
  } as ProfileCuttingReport
}

test('多设备按快照的北京时间展开，同日更新后按新终点缩放，已过的采集空档仍保留', async () => {
  const view = mount(ProfileMachineTimeline, { props: { report: report('2026-12-23T02:00:00Z') } })
  const end = () => view.findAll('.pc-tl-tick').at(-1)?.text()
  const segment = () => view.get<HTMLElement>('.pc-tl-seg').element.style
  expect(view.findAll('.pc-tl-track')).toHaveLength(2)
  expect(end()).toBe('10:00')
  expect(segment().left).toBe('50%')
  expect(segment().width).toBe('50%')
  await view.setProps({ report: report('2026-12-23T10:35:17+08:00') })
  expect(end()).toBe('10:35')
  expect(view.get('.pc-tl-needle-pill').text()).toBe('10:00')
  expect(parseFloat(segment().width)).toBeCloseTo(18000 / 38117 * 100)
  const updated = report('2026-12-23T04:00:00.429Z', '12:00:00.446')
  updated.last_sample = `${day}T12:00:00.466`
  await view.setProps({ report: updated })
  expect(end()).toBe('12:00')
  expect(view.get('.pc-tl-needle-pill').text()).toBe('12:00')
  expect(parseFloat(segment().width)).toBeCloseTo(7 / 12 * 100)
  await view.get('.pc-tl-seg').trigger('mouseenter')
  expect(view.get('.pc-tl-tip').text()).toContain('05:00:00 – 12:00:00')
})

test('历史日保留全天刻度，采集提前结束不压缩日历', () => {
  const view = mount(ProfileMachineTimeline, { props: { report: report('2026-12-23T16:00:00Z') } })
  const ticks = view.get('.pc-tl-ruler').findAll('.pc-tl-tick')
  expect(ticks[0].text()).toBe('00:00')
  expect(ticks.at(-1)?.text()).toBe('24:00')
  expect(parseFloat(view.get<HTMLElement>('.pc-tl-seg').element.style.width)).toBeCloseTo(5 / 24 * 100)
})
