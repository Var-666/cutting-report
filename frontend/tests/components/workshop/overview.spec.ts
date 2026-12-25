// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import WorkshopStructureCharts from '@/components/workshop/WorkshopStructureCharts.vue'
import WorkshopMetrics from '@/components/workshop/WorkshopMetrics.vue'
import type { WorkshopResult } from '@/types/reports'
import { workshopReportQuery } from '@/utils/reportRouteState'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

async function readTooltip(target: HTMLElement) {
  if (!globalThis.ResizeObserver) {
    vi.stubGlobal('ResizeObserver', class {
      observe() {}
      unobserve() {}
      disconnect() {}
    })
  }
  target.focus()
  await flushPromises()
  return document.querySelector('[role="tooltip"]')?.textContent
}

const day = '2026-10-08'
const result: WorkshopResult = {
  report: {
    scope_machine_no: 'Cutter01', report_date: day, generated_at: null, item_count: 15,
    pending_count: 10, confirmed_count: 5, confirmation_rate: 33.333, project_count: 2, cut_length_m: 1234.56, work_time_seconds: 90123,
  },
  items: [], total: 0, page: 1, page_size: 10, confirmed_count: 0, project_names: [],
  duration_distribution: [], status_distribution: [], worker_summaries: [],
  top_cut_length_tasks: [], analysis_source_version: 'october',
}

test('筛选无匹配时概况仍使用日报总量，确认率显示一位小数', () => {
  const view = mount(WorkshopMetrics, { props: { result, loading: false } })
  const metrics = Object.fromEntries(view.findAll('article').map(card =>
    [card.get('div > span').text(), card.get('strong').text()],
  ))
  expect(metrics).toMatchObject({ 切割长度: '1,234.6', 总任务数: '15', 切割时间: '25:02:03', 涉及工程: '2', 确认率: '33.3' })
})

test('切换机床保留日期和工程，清除仅属于原机床的任务号', () => {
  const link = { start: day, end: day, task: '30632', task_line: 'Cutter01', project: 'P08' }
  expect(workshopReportQuery(link, 'Cutter01').taskId).toBe('30632')
  expect(workshopReportQuery(link, 'Cutter02')).toMatchObject({
    range: { start: day, end: day }, taskId: '', projectName: 'P08',
  })
})

test('单日报表保留数值，至少两天才展示趋势', async () => {
  const today = { report_date: day, task_count: 15, pending_count: 10, confirmed_count: 5, project_count: 2, confirmation_rate: 33.333 }
  const view = mount(WorkshopMetrics, { props: { result: { ...result, trend: [today] }, loading: false } })
  expect(view.text()).toContain('15项')
  expect(view.find('[role="img"][aria-label^="每日任务数量趋势"]').exists()).toBe(false)
  const yesterday = { ...today, report_date: '2026-10-07', task_count: 12 }
  await view.setProps({ result: { ...result, trend: [yesterday, today] } })
  expect(view.get('[role="img"][aria-label^="每日任务数量趋势"]').findAll('rect')).toHaveLength(2)
})

test('任务结构区分查询中、无任务和有任务但缺少时长与长度', async () => {
  const view = mount(WorkshopStructureCharts, { props: { total: 0, loading: true } })
  expect(view.get('[role="status"]').text()).toContain('正在统计任务结构')
  expect(view.text()).not.toContain('暂无可统计任务')
  await view.setProps({ loading: false })
  expect(view.get('[role="status"]').text()).toContain('当前筛选范围暂无可统计任务')
  await view.setProps({ total: 2 })
  expect(view.findAll('article').map(card => card.get('[role="status"]').text())).toEqual([
    '暂无时长分布数据', '当前任务暂无有效切割长度',
  ])
  expect(view.find('[role="img"]').exists()).toBe(false)
})

test('时长分布显示任务数和占比，排行显示完整程序号和切割长度', async () => {
  const view = mount(WorkshopStructureCharts, {
    attachTo: document.body,
    props: {
      total: 12,
      durationDistribution: [{ key: 'short', label: '5 分钟以内', count: 3 }, { key: 'unknown', label: '暂无时长', count: 9 }],
      topCutLengthTasks: [{ task_id: 'T1', segment_name: null, program_no: 'P01-1234567890-ABC.gen', cut_length_m: 235.37 }],
    },
  })
  expect(view.get('[role="img"]').attributes('aria-label')).toContain('共 12 项')
  expect(view.get('[aria-label="任务时长分布明细"]').text()).toContain('75.0%')
  expect(await readTooltip(view.get<HTMLElement>('.ws-dist-row').element)).toContain('5 分钟以内 · 3 项 · 占比 25.0%')
  expect(await readTooltip(view.get<HTMLElement>('.ws-top-row').element)).toContain('P01-1234567890-ABC.gen · 切割长度 235.4 米')
})

test('确认进度提示使用日报总数，趋势提示与最近 12 天的柱子一一对应', async () => {
  const trend = Array.from({ length: 13 }, (_, i) => ({
    report_date: `2026-10-${i + 10}`, task_count: 3, pending_count: 2, confirmed_count: 1, project_count: 1, confirmation_rate: 100 / 3,
  }))
  const view = mount(WorkshopMetrics, { attachTo: document.body, props: { result: { ...result, trend }, loading: false } })
  expect(await readTooltip(view.get<HTMLElement>('.wm-track').element)).toContain('已确认 5 项（33.3%）· 待确认 10 项（66.7%）')
  const chart = view.get('[aria-label^="每日任务确认率趋势"]')
  const tip = await readTooltip(chart.element.parentElement!)
  expect(tip).not.toContain('2026-10-10')
  expect(tip).toContain('2026-10-11')
  expect(tip).toContain('2026-10-22')
  expect(tip?.split('33.3%').length).toBe(13)
})

test('零切割长度正常显示，缺失工时不显示为零', () => {
  const report = { ...result.report!, cut_length_m: 0, work_time_seconds: null }
  const view = mount(WorkshopMetrics, { props: { result: { ...result, report }, loading: false } })
  const metrics = view.findAll('article').map(card => card.text())
  expect(metrics).toContain('切割长度0.0米')
  expect(metrics).toContain('切割时间--')
})
