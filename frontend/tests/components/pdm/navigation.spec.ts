import { expect, test } from 'vitest'
import { pdmChartRows } from '@/utils/pdmReport'
import { pdmQuery } from '@/api/pdmStatistics'
import { pdmNavigationItems, pdmProjectCharts, pdmSelection, pdmSelectionTables } from '@/utils/pdmNavigation'

const directory = {
  equipment: {
    projects: [{ value: 'p1', label: '海岳' }],
    professions: [{ value: 'f1', label: '船体' }, { value: 'f2', label: '船体' }],
  },
  drawing: {
    projects: [{ value: 'p1', label: '海岳' }, { value: 'p2', label: '海星' }],
    professions: [{ value: 'f3', label: '船体' }, { value: 'f4', label: '电气' }, { value: 'f5', label: '工法涂装' }],
  },
}

test('专业入口固定为模板八项，模板外旧链接和无匹配编号的专业不发起全量查询', () => {
  expect(pdmNavigationItems(directory).professions).toEqual(['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法'])
  expect(pdmSelection({ profession: '工法涂装', type: '详设图纸' }, directory)).toBeUndefined()
  expect(pdmSelection({ profession: '工法', type: '详设图纸' }, directory)).toBeUndefined()
})

test('同名专业合并为一个入口，按所选资料类型提交对应分支的全部专业编号', () => {
  const choice = pdmSelection({ profession: '船体', type: '设备资料' }, directory)
  expect(pdmQuery(choice!.filters)).toMatchObject({
    group_by: 'profession', document_kinds: ['equipment'],
    equipment: { professions: ['f1', 'f2'], types: [] },
  })
  const drawing = pdmSelection({ profession: '船体', type: '详设图纸' }, directory)
  expect(pdmQuery(drawing!.filters)).toMatchObject({
    document_kinds: ['drawing'], drawing: { professions: ['f3'], types: [] },
  })
  expect(pdmSelection({ profession: '船体', type: '送审图' }, directory)).toEqual(drawing)
  expect(pdmSelection({ profession: '船体', type: '详设送审图' }, directory)).toEqual(drawing)
  expect(pdmSelection({ profession: '船体', type: '设备技术协议-按设备统计' }, directory)).toEqual(choice)
  expect(pdmSelection({ profession: '船体', type: '设备审批表' }, directory)).toEqual(choice)
  expect(pdmSelection({ profession: '船体', type: '设备认可资料' }, directory)).toEqual(choice)
  expect(pdmSelection({ profession: '电气', type: '设备资料' }, directory)).toBeUndefined()
})

test('项目直达同时查询两种资料，失效的项目不会查询全部数据', () => {
  expect(pdmNavigationItems(directory).projects).toHaveLength(2)
  const all = pdmSelection({ project: '' }, directory)
  expect(pdmQuery(all!.filters)).toMatchObject({ equipment: { projects: [] }, drawing: { projects: [] } })
  const choice = pdmSelection({ project: 'p2' }, directory)
  expect(pdmQuery(choice!.filters)).toMatchObject({
    group_by: 'project', document_kinds: ['equipment', 'drawing'],
    equipment: { projects: ['p2'], types: [] }, drawing: { projects: ['p2'], types: [] },
  })
  const multi = pdmSelection({ project: ['p2', 'p1', 'p2'] }, directory)
  expect(pdmQuery(multi!.filters)).toMatchObject({
    group_by: 'project', equipment: { projects: ['p2', 'p1'] }, drawing: { projects: ['p2', 'p1'] },
  })
  expect(pdmSelection({ project: 'removed' }, directory)).toBeUndefined()
})

test('详设图纸按七类小计展示，空分类保留位置，项目明细不混入图表', () => {
  const totals = { total: 4, completed: 3, on_time: 2, total_rate: 75, on_time_rate: 50 }
  const empty = { total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null }
  const categories = ['预审图', '送审图', '船东退审图', '船检退审图', 'O版图', '详设下发图', '完工图']
  const rows = categories.flatMap((category, index) => [
    { ...(index ? empty : totals), category, group_name: '海星' },
    { ...(index ? empty : totals), category, subtotal: true },
  ])
  const [table] = pdmSelectionTables({
    start_date: '2026-12-01', end_date: '2026-12-31', group_by: 'profession', summaries: { drawing: totals },
    tables: [{ kind: 'drawing', key: 'drawing:profession:船体', title: '详设图纸', group_label: '项目', scope_label: '船体',
      totals, rows }],
  })
  const labels = ['详设预审图', '详设送审图', '详设船东退审图', '详设船检退审图', '详设O版图', '详设图下发', '完工图']
  expect(pdmChartRows(table).map(row => row.category)).toEqual(labels)
  expect(pdmChartRows(table).map(row => row.total_rate)).toEqual([75, null, null, null, null, null, null])
  expect(table.group_label).toBeNull()
  expect(table.rows.map(row => row.category)).toEqual(labels)
  expect(table.rows.map(row => row.total)).toEqual([4, 0, 0, 0, 0, 0, 0])
  expect(table.totals).toEqual(totals)
})

test('全部项目对比合并两类资料的项目目录，同名项目按编号区分，保留缺失率', () => {
  const totals = { total: 2, completed: 1, on_time: 0, total_rate: 50, on_time_rate: 0 }
  const report = {
    start_date: '2026-12-01', end_date: '2026-12-19', group_by: 'project' as const, summaries: { drawing: totals, equipment: totals },
    tables: (['equipment', 'drawing'] as const).map((kind, index) => ({
      kind, key: kind + ':project:p' + index, title: kind, group_label: '专业', scope_label: '海岳', totals,
      rows: [{ ...totals, subtotal: true, category: index ? '预审图' : '设备认可图' }],
    })),
  }
  const equipment = pdmProjectCharts(report, 'equipment', [])[2]
  const drawing = pdmProjectCharts(report, 'drawing', [])[0]
  expect(pdmChartRows(equipment, true).map(row => [row.group_id, row.total_rate])).toEqual([['p0', 50], ['p1', null]])
  expect(pdmChartRows(drawing, true).map(row => [row.group_id, row.total_rate])).toEqual([['p0', null], ['p1', 50]])
})
