// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import type { EChartsOption } from 'echarts'
import { init, setPlatformAPI } from 'echarts/core'
import { lightTheme } from 'naive-ui'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import WeldingChart from '../src/components/WeldingChart.vue'
import { useThemeStore } from '../src/store/modules/theme'
import { weldingMonthlyTrendOption, weldingProcessOption } from '../src/utils/weldingChartOptions'
import { weldingProcessRows, weldingMetricSeries } from '../src/utils/weldingReport'
import { emptyWeldingSummary } from './type-fixtures'

vi.mock('echarts/core', async importOriginal => {
  const actual = await importOriginal<typeof import('echarts/core')>()
  return {
    ...actual,
    // jsdom has no layout. Supply dimensions while retaining ECharts' real SVG and legend state.
    init: vi.fn<typeof actual.init>((_node, theme, options) => actual.init(null, theme, { ...options, ssr: true, width: 600, height: 280 })),
  }
})

enableAutoUnmount(afterEach)
beforeEach(() => {
  setPlatformAPI({ measureText: text => ({ width: text.length * 8 }) })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.mocked(init).mockClear()
  localStorage.clear()
})

function stubResizeObserver() {
  const observers: { notify: (entries?: Partial<ResizeObserverEntry>[]) => void; observe: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> }[] = []
  vi.stubGlobal('ResizeObserver', class {
    observe = vi.fn()
    disconnect = vi.fn()
    constructor(notify: (entries?: Partial<ResizeObserverEntry>[]) => void) { observers.push({ notify, observe: this.observe, disconnect: this.disconnect }) }
  })
  return observers
}

function trend(month: string, length: number, pieces: number): EChartsOption {
  const option = weldingMonthlyTrendOption([{
    production_month: month, period_start: `${month}-01`, period_end: `${month}-28`,
    weld_length_m: length, involved_part_count: pieces, job_count: pieces, working_hours: 1,
    welding_time: 1, waiting_time: null,
  }], lightTheme.common)
  return { ...option, legend: { ...option.legend, selectedMode: 'multiple' } }
}

function mountChart() {
  const observers = stubResizeObserver()
  const pinia = createPinia()
  const theme = useThemeStore(pinia)
  theme.setThemeScheme('light')
  const wrapper = mount(WeldingChart, {
    props: { option: trend('2026-09', 12, 2), label: '生产趋势' },
    global: { plugins: [pinia] },
  })
  return { wrapper, theme, observers, chart: vi.mocked(init).mock.results[0].value }
}

test('a chart below the viewport initializes with the latest series only on approach', async () => {
  stubResizeObserver()
  let notify!: (entries: { isIntersecting: boolean; time: number }[]) => void
  const disconnect = vi.fn()
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: typeof notify) { notify = callback }
    observe() {}
    disconnect = disconnect
  })
  const wrapper = mount(WeldingChart, {
    props: { option: trend('2026-09', 12, 2), label: '月度趋势' },
    global: { plugins: [createPinia()] },
  })
  await wrapper.vm.$nextTick()
  notify([{ isIntersecting: false, time: 1 }])
  await wrapper.setProps({ option: trend('2026-10', 22, 3) })
  expect(init).not.toHaveBeenCalled()
  notify([{ isIntersecting: true, time: 2 }])
  await wrapper.vm.$nextTick()
  expect(init).toHaveBeenCalledOnce()
  expect(vi.mocked(init).mock.results[0].value.getOption().series[0].data).toEqual([22])
  expect(disconnect).toHaveBeenCalledOnce()
})

test('updating data preserves legend selection and the observed SVG chart instance', async () => {
  const { wrapper, observers, chart } = mountChart()
  expect(init).toHaveBeenCalledWith(wrapper.element, undefined, { renderer: 'svg' })
  chart.dispatchAction({ type: 'legendUnSelect', name: '焊接件数' })
  await wrapper.setProps({ option: trend('2026-10', 22, 3) })
  expect(init).toHaveBeenCalledOnce()
  const option = chart.getOption()
  expect(option).toMatchObject({ series: [{ data: [22] }, { data: [3] }], legend: [{ selected: { 焊接件数: false } }] })
  const resize = vi.spyOn(chart, 'resize')
  const notifySize = (width: number) => observers[0].notify([{ contentRect: new DOMRectReadOnly(0, 0, width, 280) }])
  notifySize(600)
  notifySize(0)
  expect(resize).not.toHaveBeenCalled()
  notifySize(780)
  expect(resize).toHaveBeenCalledOnce()
  resize.mockClear()
  observers[0].notify()
  expect(resize).toHaveBeenCalledOnce()
})

test('changing the theme rebuilds the chart and leaving disconnects its observer', async () => {
  const { wrapper, theme, observers, chart } = mountChart()
  theme.setThemeScheme('dark')
  await wrapper.vm.$nextTick()
  expect(chart.isDisposed()).toBe(true)
  expect(init).toHaveBeenCalledTimes(2)
  expect(init).toHaveBeenLastCalledWith(wrapper.element, 'dark', { renderer: 'svg' })
  expect(observers).toHaveLength(1)
  const currentChart = vi.mocked(init).mock.results[1].value
  wrapper.unmount()
  expect(currentChart.isDisposed()).toBe(true)
  expect(observers[0].disconnect).toHaveBeenCalledOnce()
})

test('process charts and metric series preserve unknown types, zero values and missing data without invented trends', () => {
  const rows = weldingProcessRows({ flat_length_m: 0, unknown_length_m: 2 })
  assert.equal(rows.find(row => row.key === 'flat_length_m')?.length, 0)
  assert.equal(rows.find(row => row.key === 'vertical_length_m')?.length, null)
  expect(weldingProcessOption(rows, [])).toMatchObject({ series: [{ data: [{ name: '未知工艺', value: 2 }] }] })
  const today = { ...emptyWeldingSummary, production_date: '2026-10-27' }
  const yesterday = { ...emptyWeldingSummary, production_date: '2026-10-26', job_count: 3 }
  assert.deepEqual(weldingMetricSeries({ daily: [today, yesterday] }, 'job_count'), [3, 0])
  // Archived records may omit measurements present in the current response schema.
  Reflect.deleteProperty(today, 'working_hours')
  assert.deepEqual(weldingMetricSeries({ daily: [today] }, 'working_hours'), [null])
})
