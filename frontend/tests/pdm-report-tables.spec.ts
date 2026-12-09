// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useThemeStore } from '../src/store/modules/theme'
import type { PdmStatisticsReport } from '../src/api/generated/types.gen'
import { createPdmFilters } from '../src/utils/pdmFilters'
import { pdmReportRegion, pdmReportSections, unassignedPdmGroups } from '../src/utils/pdmReport'
import { renderComponent } from './vue-component-helpers.mjs'
import { checkElement, period, renderedDocument, table, totals } from './pdm-test-data'

test('both global cards display on-time, total and unfinished rates from document counts', async () => {
  setActivePinia(createPinia())
  const html = await renderComponent('components/pdm/PdmCompletionCards', { loading: false, overview: {
    equipment: { total: 8, completed: 5, on_time: 3, total_rate: 62.5, on_time_rate: 37.5 },
    drawing: { total: 4, completed: 3, on_time: 2, total_rate: 75, on_time_rate: 50 },
  } })
  for (const label of ['按时完成率', '总完成率', '未完成率']) assert.equal(html.split(`>${label}</dt>`).length - 1, 2)
  const values = [...html.matchAll(/<dd\b[^>]*>([\s\S]*?)<\/dd>/g)].map(match => match[1].replace(/<[^>]*>/g, '').trim())
  assert.deepEqual(values, ['37.50%', '62.50%', '37.50%', '50.00%', '75.00%', '25.00%'])
  assert.ok(html.includes('设备资料完成率'))
  assert.ok(html.includes('详设图纸完成率'))
  assert.ok(html.includes('全部数据 · 总数 8 · 已完成 5 · 未完成 3'))
})

test('empty and unavailable global cards keep all three rates unknown instead of zero', async () => {
  setActivePinia(createPinia())
  const empty = { total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null }
  for (const overview of [null, { equipment: empty, drawing: empty }]) {
    const html = await renderComponent('components/pdm/PdmCompletionCards', { loading: false, overview })
    assert.equal((html.match(/—/g) || []).length, 6)
    assert.doesNotMatch(html, /NaN|Infinity/)
  }
})

test('loading global cards show a loading state for each of the three rates', async () => {
  setActivePinia(createPinia())
  const html = await renderComponent('components/pdm/PdmCompletionCards', { loading: true, overview: null })
  for (const kind of ['设备资料', '详设图纸']) {
    for (const label of ['按时完成率', '总完成率', '未完成率']) assert.ok(html.includes(`${kind}${label}正在加载`))
  }
  assert.doesNotMatch(html, /NaN|Infinity|0\.00/)
})

test('global category cards expose keyboard-operable selection while retaining both sets of metrics', async () => {
  setActivePinia(createPinia())
  for (const activeKind of ['equipment', 'drawing']) {
    const html = await renderComponent('components/pdm/PdmCompletionCards', { loading: false, overview: { equipment: totals, drawing: totals }, activeKind })
    assert.equal((html.match(/role="button"/g) || []).length, 2)
    assert.equal((html.match(/tabindex="0"/g) || []).length, 2)
    assert.equal((html.match(/aria-pressed="true"/g) || []).length, 1)
    assert.equal((html.match(/aria-pressed="false"/g) || []).length, 1)
    assert.ok(html.includes('设备资料完成率')); assert.ok(html.includes('详设图纸完成率'))
  }
})

test('report keeps the document merged title, grouped completion headers and total row', async () => {
  const html = await renderComponent('components/pdm/PdmSummaryTable', { table: table(), startDate: '2026-11-01', endDate: '2026-11-10', queried: true })
  assert.equal(checkElement(renderedDocument(html), 'th[colspan="3"]').textContent, '设备资料计划完成汇总表')
  assert.equal(checkElement(renderedDocument(html), 'th[colspan="2"][scope="colgroup"]').textContent, '完成率')
  for (const label of ['图纸总数', '已完成数', '按计划完成数', '按时完成率', '总完成率', '2026-11-01 ～ 2026-11-10', '25.00%', '50.00%', '总计']) assert.ok(html.includes(label), label)
  assert.match(html, /<tfoot\b/)
})

test('professional and project reports preserve vertical category spans and per-category totals', async () => {
  for (const group of ['专业', '项目']) {
    const value = table(true); value.group_label = group
    const html = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '2026-11-01', endDate: '2026-11-10', queried: true })
    assert.equal(checkElement(renderedDocument(html), 'th[colspan="4"]').textContent, '设备资料计划完成汇总表')
    assert.equal(checkElement(renderedDocument(html), 'th[rowspan="2"][scope="rowgroup"]').textContent, '技术协议-按设备计')
    assert.ok(html.includes('船体'))
    assert.doesNotMatch(html, /<tfoot\b/)
  }
})

test('all equipment and drawing templates retain every category and the document header and total structure', async () => {
  const categories = {
    equipment: ['技术协议-按设备计', '技术协议-按协议计', '设备认可图', '设备工作资料', '设备完工资料'],
    drawing: ['预审图', '送审图', '船东退审图', '船检退审图', 'O版图', '详设下发图', '完工图'],
  }
  for (const [kind, labels] of Object.entries(categories)) {
    for (const group of [null, '专业', '项目']) {
      const names = group === '专业' ? ['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法'] : ['项目一', '项目二']
      const zero = { total: 0, completed: 0, on_time: 0, total_rate: null, on_time_rate: null }
      const value = { ...table(), kind, title: `${kind === 'equipment' ? '设备资料' : '详设图纸'}计划完成汇总表`, group_label: group, totals: zero,
        rows: labels.flatMap(category => group
          ? [...names.map(name => ({ category, group_id: name, group_name: name, subtotal: false, ...zero })), { category, group_id: '', group_name: '总计', subtotal: true, ...zero }]
          : [{ category, group_id: '', group_name: '', subtotal: false, ...zero }]),
      }
      const html = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '2026-11-01', endDate: '2026-11-30', queried: true })
      assert.equal([...html.matchAll(/scope="rowgroup"/g)].length, labels.length)
      assert.equal([...html.matchAll(new RegExp(`rowspan="${group ? names.length + 1 : 1}" scope="rowgroup"`, 'g'))].length, labels.length)
      assert.equal(/<tfoot\b/.test(html), !group)
      assert.equal([...renderedDocument(html).querySelectorAll('td, th')].filter(cell => cell.textContent === '总计').length, group ? labels.length : 1)
      assert.equal(checkElement(renderedDocument(html), 'th[colspan="2"][scope="colgroup"]').textContent, '完成率')
      assert.deepEqual([...html.matchAll(/scope="rowgroup"[^>]*data-category="([^"]+)"/g)].map(match => match[1]), labels)
    }
  }
})

test('zero denominator stays unavailable and initial empty table explains query state', async () => {
  const value = table(); value.rows[0].on_time_rate = value.rows[0].total_rate = null
  const html = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '', endDate: '', queried: true })
  assert.ok(html.includes('—'))
  value.rows = []
  const empty = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '', endDate: '', queried: false })
  assert.ok(empty.includes('选择时间段及筛选条件后查询'))
})

test('documents outside the fixed profession rows remain explained outside the template', async () => {
  const value = table(true)
  value.totals = { ...totals, total: 7 }
  const html = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '2026-11-01', endDate: '2026-11-30', queried: true })
  assert.ok(checkElement(renderedDocument(html), 'table + p[role="note"]').textContent?.startsWith('有 3 份文档'))
  assert.ok(html.includes('已计入总计，未分配到专业行'))
  value.totals = totals
  const assigned = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '2026-11-01', endDate: '2026-11-30', queried: true })
  assert.doesNotMatch(assigned, /role="note"/)
})

test('missing project records are explained without adding rows to the project template', async () => {
  const value = table(true)
  value.group_label = '项目'; value.rows[0].group_name = '项目一'
  value.totals = { ...totals, total: 6 }
  const html = await renderComponent('components/pdm/PdmSummaryTable', { table: value, startDate: '2026-11-01', endDate: '2026-11-30', queried: true })
  assert.ok(checkElement(renderedDocument(html), 'table + p[role="note"]').textContent?.startsWith('有 2 份文档的项目信息缺失'))
  assert.ok(html.includes('未分配到项目行'))
  assert.ok(!html.includes('未填写'))
})

test('omitted group tables stay accounted for without double counting summary expansions', () => {
  const value = table(true)
  const report: PdmStatisticsReport = { ...period, group_by: 'summary', summaries: { equipment: { ...totals, total: 9 } }, tables: [value, value, value] }
  assert.deepEqual(unassignedPdmGroups(report), [])
  for (const mode of ['project', 'profession'] as const) {
    report.group_by = mode; report.tables = [value]
    assert.deepEqual(unassignedPdmGroups(report), [{ value: 'equipment', label: '设备资料', total: 5 }])
    report.tables = []
    assert.equal(unassignedPdmGroups(report)[0].total, 9)
  }
  report.tables = [{ ...value, totals: { ...totals, total: 9 } }]
  assert.deepEqual(unassignedPdmGroups(report), [])
})

test.each([['equipment', '设备资料'], ['drawing', '详设图纸']] as const)('%s all-project summary has a filter and bar chart with details deferred to a dialog', async (kind, title) => {
  setActivePinia(createPinia())
  useThemeStore().setThemeScheme('light')
  const filters = createPdmFilters(); filters.documentKinds = [kind]
  const key = `${kind}:summary`
  const report: PdmStatisticsReport = { ...period, group_by: 'summary', summaries: { [kind]: totals }, tables: [{ ...table(), kind, key, title: `${title}计划完成汇总表` }] }
  const section = pdmReportSections.find(section => section.key === key)
  assert.ok(section)
  const region = pdmReportRegion(section, filters, report)
  const html = await renderComponent('components/pdm/PdmReportPanel', { region })
  assert.ok(html.includes(`筛选${title} · 所有项目`))
  assert.ok(html.includes('按时完成率与总完成率柱状图'))
  assert.ok(!html.includes('pdm-completion-pies'))
  assert.doesNotMatch(html, /<(table|form)\b/)
})

test('both partition templates have their own visible query entry before any results exist', async () => {
  for (const section of pdmReportSections.filter(section => section.groupBy !== 'summary')) {
    const region = pdmReportRegion(section, createPdmFilters())
    const html = await renderComponent('components/pdm/PdmReportPanel', { region })
    assert.ok(html.includes(section.title))
    assert.ok(html.includes(`筛选${section.title}`))
    assert.ok(html.includes('请选择条件后查询本表'))
    assert.doesNotMatch(html, /<form\b|<table\b/)
    region.queried = true
    const empty = await renderComponent('components/pdm/PdmReportPanel', { region })
    assert.ok(empty.includes('当前筛选范围没有可展示的分表'))
    assert.ok(empty.includes(`筛选${section.title}`))
  }
})

test('all six fixed regions retain independent filters and accept only their own template results', () => {
  const simple = table(), professional = table(true)
  const project = { ...professional, key: 'equipment:all:project', group_label: '项目' }
  const drawing = { ...simple, key: 'drawing:summary', kind: 'drawing' as const }
  const report: PdmStatisticsReport = { ...period, group_by: 'summary', summaries: { equipment: totals, drawing: totals }, tables: [simple, drawing, professional, project] }
  const filters = createPdmFilters()
  const regions = pdmReportSections.map(section => pdmReportRegion(section, filters, report))
  assert.equal(regions.filter(region => region.section.kind === 'equipment').length, 5)
  assert.equal(regions.filter(region => region.section.kind === 'drawing').length, 1)
  assert.deepEqual(regions.map(region => region.panels.map(panel => panel.table.key)), [
    ['equipment:summary'], ['equipment:all:profession'], ['equipment:all:project'], [], [], ['drawing:summary'],
  ])
  regions[0].filters.equipment.projects.push('edited')
  assert.deepEqual(regions[1].filters.equipment.projects, [])
  assert.deepEqual(filters.equipment.projects, [])
  filters.equipment.projects = ['p2']; filters.startDate = '2026-10-01'; filters.endDate = '2026-10-31'; filters.dateBasis = 'actual'
  const changed = pdmReportRegion(regions[1].section, filters, report)
  assert.equal(changed.panels.length, 1)
  assert.equal(changed.panels[0].table.key, professional.key)
  assert.deepEqual(changed.filters.documentKinds, ['equipment'])
  assert.deepEqual(changed.filters.equipment.projects, ['p2'])
  assert.equal(changed.filters.dateBasis, 'actual')
  assert.equal(regions[2].filters.dateBasis, 'actual')
  assert.equal(regions[2].filters.startDate, createPdmFilters().startDate)
  assert.equal(regions[5].filters.startDate, createPdmFilters().startDate)
})

test('project and profession tables receive their own narrowed scopes after splitting', () => {
  const filters = createPdmFilters(); filters.documentKinds = ['equipment']
  const first = { ...table(true), key: 'equipment:project:p1', scope_label: '项目一' }
  const second = { ...first, key: 'equipment:project:p2', scope_label: '项目二' }
  filters.groupBy = 'project'
  const report: PdmStatisticsReport = { ...period, group_by: 'project', summaries: { equipment: { ...totals, total: 8 } }, tables: [first, second] }
  const projectSection = pdmReportSections.find(section => section.key === 'equipment:project')
  const professionSection = pdmReportSections.find(section => section.key === 'equipment:profession')
  assert.ok(projectSection && professionSection)
  const projectRegion = pdmReportRegion(projectSection, filters, report)
  const panels = projectRegion.panels
  assert.deepEqual(projectRegion.filters.equipment.projects, [])
  assert.deepEqual(panels.map(panel => panel.filters.equipment.projects), [['p1'], ['p2']])
  filters.groupBy = 'profession'; report.group_by = 'profession'
  report.tables = [{ ...first, key: 'equipment:profession:船体' }]
  const options = { equipment: { professions: [{ value: 'f1', label: '船体' }, { value: 'f2', label: '船体' }, { value: 'f3', label: '轮机' }] } }
  assert.deepEqual(pdmReportRegion(professionSection, filters, report, options).panels[0].filters.equipment.professions, ['f1', 'f2'])
  filters.equipment.professions = ['f1']
  assert.deepEqual(pdmReportRegion(professionSection, filters, report, options).panels[0].filters.equipment.professions, ['f1'])
  report.tables = []
  const empty = pdmReportRegion(professionSection, filters, report)
  assert.deepEqual(empty.panels, [])
  assert.equal(empty.queried, true)
  assert.equal(empty.omittedGroups, 8)
})
