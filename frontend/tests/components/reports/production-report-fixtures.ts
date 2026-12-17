import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NConfigProvider, darkTheme } from 'naive-ui'
import { createPinia, disposePinia } from 'pinia'
import { afterEach, beforeEach, vi } from 'vitest'
import { KeepAlive, h, onUnmounted, type VNode } from 'vue'
import { createMemoryHistory, createRouter, RouterView, type LocationQueryRaw } from 'vue-router'
import AnalysisPanel from '@/components/reports/AnalysisPanel.vue'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import WorkshopStructureCharts from '@/components/workshop/WorkshopStructureCharts.vue'
import { useThemeStore } from '@/store/modules/theme'
import EnergyPeriodReportView from '@/views/EnergyPeriodReportView.vue'
import LeadershipReportView from '@/views/LeadershipReportView.vue'
import { stubTableLayout } from '../../fixtures/table-layout-fixture.mjs'
import { reportCache } from '@/api/reportCache'
import { resetDeviceContext, setDeviceCatalog } from '@/api/deviceContext'
import { cuttingLine } from '../../fixtures/type-fixtures'

type ReportRequest = { start: string; end: string; refresh: boolean; signal?: AbortSignal | null }
type Reply = unknown
const endpoint = () => vi.fn<(request: ReportRequest) => Reply>()

export const getLeadershipRange = endpoint()
export const getLeadershipReport = endpoint()
export const getEnergyDay = endpoint()
export const getEnergyMonthlyRange = endpoint()
export const getEnergyRange = endpoint()
export const getTaskEnergyDay = endpoint()

type Observer = { observed: Element[]; notify: () => void; disconnect: ReturnType<typeof vi.fn> }

type ChartOption = {
  legend: { data: string[] }
  series: { data: (number | null)[]; type: string; yAxisIndex?: number }[]
  xAxis: { data: string[] }
  yAxis: { name: string }[]
  textStyle: { fontFamily: string }
}

const createChart = (element: HTMLElement) => ({
  getDom: () => element, setOption: vi.fn<(options: ChartOption) => void>(), resize: vi.fn(), dispose: vi.fn(),
})
const chartInit = vi.fn((element: HTMLElement, _theme?: string) => createChart(element))

vi.mock('echarts/core', async importOriginal => ({
  ...await importOriginal<typeof import('echarts/core')>(),
  init: (...args: Parameters<typeof chartInit>) => chartInit(...args),
}))

export { chartInit }

export function appliedOption(chart: ReturnType<typeof createChart>) {
  const option = chart.setOption.mock.lastCall?.[0]
  if (!option) throw new Error('Chart has no option')
  return option
}

export function chartOptions(label: string) {
  const chart = chartInit.mock.results.map(result => result.value)
    .filter(value => value.getDom().getAttribute('aria-label') === label).at(-1)
  if (!chart) throw new Error(`Missing chart ${label}`)
  return appliedOption(chart)
}

function installTransport() {
  const energyPaths: Record<string, ReturnType<typeof endpoint>> = {
    '/api/v1/energy-report/day': getEnergyDay,
    '/api/v1/energy-report/tasks': getTaskEnergyDay,
    '/api/v1/energy-report/range': getEnergyRange,
    '/api/v1/energy-report/monthly-range': getEnergyMonthlyRange,
  }
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, options) => {
    const url = new URL(String(input), 'http://localhost')
    const params = url.searchParams
    if (url.pathname.endsWith('/cancel') || url.pathname === '/api/v1/operations/browser') return Response.json({})
    const handle = url.pathname === '/api/v1/leadership-report'
      ? params.has('start_date') ? getLeadershipRange : getLeadershipReport
      : energyPaths[url.pathname]
    if (!handle) throw new Error(`Unexpected report request ${url.pathname}`)
    const data = await handle({
      start: params.get('start_date') ?? '', end: params.get('end_date') ?? '',
      refresh: params.get('refresh') === 'true', signal: options?.signal,
    })
    return Response.json({ success: true, data })
  })
}

export function taskEnergyDay() {
  return {
    records: ['实测', '插值', '平均速率补齐；有效时段 08:00～08:30', '缺失', '计数器重置'].map((note, index) => ({
      task_id: String(index),
      project_code: index ? 'CMYZ0170' : null, ship_no: index ? '非船' : '', segment_name: index ? '804C' : '  ',
      production_time: `2026-11-07T08:0${index}:00`, energy_note: note,
      electricity_consumption: 27.4, gas_consumption: [0, 1, 1, null, null][index],
    })),
    equipment_scope: ['Cutter01'], units: { electricity: 'kWh', gas: 'Nm³' },
    summary: { task_count: 5, total_electricity_consumption: 137, total_gas_consumption: 2 },
  }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  Object.defineProperty(Element.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  reportCache.clear()
  resetDeviceContext()
  setDeviceCatalog({ default_device_id: 'cutting-a', items: [cuttingLine('cutting-a')] })
  vi.resetAllMocks()
  installTransport()
  const production = { period_start: '2026-11-07', task_count: 3, cut_length_m: 25.1, groove_length_m: 0, work_time_seconds: 900 }
  getLeadershipReport.mockResolvedValue({
    snapshot: { data_as_of: '2026-11-07' }, analysis_source_version: 'leadership-default',
    analysis_summary_source_version: 'leadership-twelve-months',
    daily_records: [production], monthly_records: [{ ...production, period_start: '2026-11-01' }],
    current_month_total: production, twelve_month_total: production,
  })
  getEnergyDay.mockResolvedValue({})
  getTaskEnergyDay.mockResolvedValue(taskEnergyDay())
  getEnergyMonthlyRange.mockResolvedValue({
    analysis_source_version: 'energy-twelve-months',
    rows: [{ report_date: '2026-11-01', task_count: 5, electricity: { value: 137 }, gas: { value: 2 } }],
  })
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(Element.prototype, 'scrollTo')
})

export type ReportKind = 'equipment' | 'leadership' | 'workshop'

export async function openReport(kind: ReportKind = 'equipment', query: LocationQueryRaw = {}) {
  if (!vi.isFakeTimers()) vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-07T04:00:00Z'))
  stubTableLayout()
  vi.stubGlobal('matchMedia', () => Object.assign(new EventTarget(), { matches: false }))
  const observers: Observer[] = []
  vi.stubGlobal('ResizeObserver', class {
    observed: Element[] = []
    disconnect = vi.fn()
    constructor(readonly notify: () => void) { observers.push(this) }
    observe(node: Element) { this.observed.push(node) }
  })
  const workshop = { render: () => h(WorkshopStructureCharts, {
    durationDistribution: [{ key: 'short', label: '短任务', count: 4 }],
    statusDistribution: [{ key: 'confirmed', label: '已确认', count: 4 }],
    topCutLengthTasks: [{ task_id: '1', segment_name: 'A001', program_no: 'GEN01', cut_length_m: 12 }],
  }) }
  const component = { equipment: EnergyPeriodReportView, leadership: LeadershipReportView, workshop }[kind]
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: `/${kind}`, name: `${kind}-report`, component },
      { path: '/other', component: { render: () => h('h1', '其他报表') } },
    ],
  })
  await router.push({ path: `/${kind}`, query })
  const pinia = createPinia()
  const theme = useThemeStore(pinia)
  theme.setThemeScheme('light')
  const wrapper = mount({
    setup() { onUnmounted(() => disposePinia(pinia)) },
    render: () => h(NConfigProvider, { theme: theme.darkMode ? darkTheme : null, themeOverrides: theme.naiveTheme }, {
      default: () => h(RouterView, {}, {
        default: ({ Component }: { Component: VNode }) => h(KeepAlive, {}, { default: () => Component }),
      }),
    }),
  }, {
    global: { plugins: [router, pinia], components: { AppSelect, AppDatePicker }, stubs: { AnalysisPanel: true } },
  })
  await flushPromises()
  return { wrapper, router, theme, observers }
}
