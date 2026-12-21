// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import WorkshopMetrics from '@/components/workshop/WorkshopMetrics.vue'
import type { WorkshopResult } from '@/types/reports'
import { workshopReportQuery } from '@/utils/reportRouteState'

const day = '2026-10-08'
const result: WorkshopResult = {
  report: {
    scope_machine_no: 'Cutter01', report_date: day, generated_at: null, item_count: 15,
    pending_count: 10, confirmed_count: 5, confirmation_rate: 33.333, project_count: 2,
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
  expect(metrics).toMatchObject({ 全部任务: '15', 已确认: '5', 待确认: '10', 确认率: '33.3' })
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
  expect(view.get('strong').text()).toBe('15')
  expect(view.find('[role="img"][aria-label^="每日任务数量趋势"]').exists()).toBe(false)
  const yesterday = { ...today, report_date: '2026-10-07', task_count: 12 }
  await view.setProps({ result: { ...result, trend: [yesterday, today] } })
  expect(view.get('[role="img"][aria-label^="每日任务数量趋势"]').findAll('rect')).toHaveLength(2)
})
