// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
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

function setTrackWidth(track: Element, width: number) {
  vi.spyOn(track, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, width, 40))
}

test('悬停自动运行图例时同时突出两台设备的运行区间，移出后恢复', async () => {
  const view = mount(ProfileMachineTimeline, { props: { report: report('2026-12-23T02:00:00Z') } })
  const running = view.findAll('button').find(item => item.text().includes('自动运行'))!
  await running.trigger('mouseenter')
  expect(view.findAll('.pc-tl-track .is-hot')).toHaveLength(2)
  await running.trigger('mouseleave')
  expect(view.findAll('.is-hot, .is-dim')).toHaveLength(0)
})

test('多设备按快照的北京时间展开，指针只显示当前设备的区间，时间轴随快照缩放', async () => {
  const view = mount(ProfileMachineTimeline, { props: { report: report('2026-12-23T02:00:00Z') } })
  const end = () => view.findAll('.pc-tl-tick').at(-1)?.text()
  const tracks = view.findAll('.pc-tl-track')
  expect(tracks).toHaveLength(2)
  const track = tracks[0]
  setTrackWidth(track.element, 1000)
  expect(end()).toBe('10:00')
  await track.trigger('mousemove', { clientX: 499 })
  expect(view.find('.pc-tl-tip').exists()).toBe(false)
  await track.trigger('mousemove', { clientX: 500 })
  expect(view.findAll('.pc-tl-tip')).toHaveLength(1)
  expect(view.get('.pc-tl-tip').text()).toContain('05:00:00 – 10:00:00')
  await view.setProps({ report: report('2026-12-23T10:35:17+08:00') })
  expect(end()).toBe('10:35')
  expect(view.get('.pc-tl-needle-pill').text()).toBe('10:00')
  expect(view.find('.pc-tl-tip').exists()).toBe(false)
  await track.trigger('mousemove', { clientX: 944 })
  expect(view.get('.pc-tl-tip').text()).toContain('05:00:00 – 10:00:00')
  await track.trigger('mousemove', { clientX: 945 })
  expect(view.find('.pc-tl-tip').exists()).toBe(false)
  const updated = report('2026-12-23T04:00:00.429Z', '12:00:00.446')
  updated.last_sample = day + 'T12:00:00.466'
  await view.setProps({ report: updated })
  expect(end()).toBe('12:00')
  expect(view.get('.pc-tl-needle-pill').text()).toBe('12:00')
  await track.trigger('mousemove', { clientX: 417 })
  expect(view.get('.pc-tl-tip').text()).toContain('05:00:00 – 12:00:00')
})

test('历史日保留全天刻度，采集提前结束不压缩日历', async () => {
  const view = mount(ProfileMachineTimeline, { props: { report: report('2026-12-23T16:00:00Z') } })
  const ticks = view.get('.pc-tl-ruler').findAll('.pc-tl-tick')
  expect(ticks[0].text()).toBe('00:00')
  expect(ticks.at(-1)?.text()).toBe('24:00')
  const track = view.get('.pc-tl-track')
  setTrackWidth(track.element, 1440)
  await track.trigger('mousemove', { clientX: 599 })
  expect(view.get('.pc-tl-tip').text()).toContain('05:00:00 – 10:00:00')
  await track.trigger('mousemove', { clientX: 600 })
  expect(view.find('.pc-tl-tip').exists()).toBe(false)
})

test('短时报警和待机精确到秒，状态切换不重叠，同状态之间的采集空档不填补', async () => {
  const data = report('2026-12-23T00:01:00+08:00')
  data.timeline = [
    { device: 'A', state: 3, start: day + 'T00:00:03', end: day + 'T00:00:07' },
    { device: 'A', state: 0, start: day + 'T00:00:07', end: day + 'T00:00:09' },
    { device: 'A', state: 0, start: day + 'T00:00:11', end: day + 'T00:00:12' },
  ]
  data.last_sample = day + 'T00:00:11'
  Object.assign(data.summary.activity, { observed_seconds: 7, expected_seconds: 60, alarm: 4, idle: 3, running: 0, utilization: 0 })
  const view = mount(ProfileMachineTimeline, { props: { report: data } })
  const track = view.get('.pc-tl-track')
  setTrackWidth(track.element, 600)
  expect(view.get('.pc-tl-uncovered').text()).toContain('00:00:53')
  await track.trigger('mousemove', { clientX: 60 })
  expect(view.get('.pc-tl-tip').text()).toContain('报警')
  expect(view.get('.pc-tl-tip').text()).toContain('00:00:04')
  await track.trigger('mousemove', { clientX: 70 })
  expect(view.get('.pc-tl-tip').text()).toContain('待机')
  expect(view.get('.pc-tl-tip').text()).toContain('00:00:02')
  await track.trigger('mousemove', { clientX: 100 })
  expect(view.find('.pc-tl-tip').exists()).toBe(false)
  await track.trigger('mousemove', { clientX: 115 })
  expect(view.get('.pc-tl-tip').text()).toContain('00:00:11 – 00:00:12')
  await track.trigger('mouseleave')
  expect(view.find('.pc-tl-tip').exists()).toBe(false)
})
