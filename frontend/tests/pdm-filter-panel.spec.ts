// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test } from 'vitest'
import { getPdmOverview, pdmQuery } from '../src/api/pdmStatistics'
import { clonePdmFilters, createPdmFilters, pdmCurrentMonth, pdmPreferences, validatePdmFilters } from '../src/utils/pdmFilters'
import { pdmReportSections } from '../src/utils/pdmReport'
import { checkElement, renderedDocument, totals } from './pdm-test-data'
import { renderComponent } from './vue-component-helpers.mjs'

test('filters remember only project/profession per document kind, and owners reset to all', () => {
  const filters = createPdmFilters({ equipment: { projects: ['p1', 'p1', 2], professions: ['f1'], responsiblePeople: ['old'] }, drawing: { projects: ['p2'] } })
  assert.deepEqual(filters.documentKinds, ['equipment', 'drawing'])
  assert.deepEqual(filters.equipment.projects, ['p1'])
  assert.equal(filters.equipment.responsiblePeople, null)
  assert.deepEqual(Object.keys(pdmPreferences(filters).equipment), ['projects', 'professions'])
  const clone = clonePdmFilters(filters)
  clone.equipment.projects.push('new')
  assert.deepEqual(filters.equipment.projects, ['p1'])
})

test('date validation supports long ranges and rejects missing, invalid and reversed dates', () => {
  const filters = createPdmFilters()
  assert.equal(validatePdmFilters(filters), '')
  filters.startDate = ''; filters.endDate = ''
  assert.ok(validatePdmFilters(filters))
  Object.assign(filters, { startDate: '2020-01-01', endDate: '2026-11-10' })
  assert.equal(validatePdmFilters(filters), '')
  filters.startDate = '2026-02-30'; assert.ok(validatePdmFilters(filters))
  filters.startDate = '2026-11-11'; assert.ok(validatePdmFilters(filters))
})

test('table filters default to the complete current month in Shanghai, including leap years and year changes', () => {
  for (const [now, startDate, endDate] of [
    ['2026-11-16T00:00:00Z', '2026-11-01', '2026-11-30'],
    ['2024-02-15T00:00:00Z', '2024-02-01', '2024-02-29'],
    ['2026-12-31T16:05:00Z', '2027-01-01', '2027-01-31'],
  ]) assert.deepEqual(pdmCurrentMonth(new Date(now)), { startDate, endDate })
})

test('filter popup shows refresh feedback without the option timestamp', async () => {
  const html = await renderComponent('components/pdm/PdmFilterBar', { modelValue: createPdmFilters(), kind: 'equipment', status: 'ready',
    options: { equipment: { meta: { report_data: { data_as_of: '2026-11-19T02:21:57Z', stale: true, refreshing: true } } } } })
  assert.ok(html.includes('设备资料筛选选项状态'))
  const status = checkElement(renderedDocument(html), '[aria-label="设备资料筛选选项状态"]')
  assert.equal(checkElement(status, 'button').textContent?.trim(), '刷新')
  for (const value of ['2026年11月19日', '数据待更新', '后台更新中', '刷新旧数据']) assert.ok(!html.includes(value))
})

test('per-table popup keeps its document kind fixed and retains grouping and all relevant filters', async () => {
  const html = await renderComponent('components/pdm/PdmFilterBar', { kind: 'equipment', modelValue: createPdmFilters(), status: 'ready' })
  assert.ok(html.includes('统计方式'))
  assert.ok(html.includes('时间段'))
  assert.ok(html.includes('设备等级'))
  for (const value of ['文档类型', '详设类型', '图纸批次']) assert.ok(!html.includes(value))
})

test('grouping mode explains each selector role, puts the partition first and preserves selections', async () => {
  for (const kind of ['equipment', 'drawing'] as const) {
    const filters = createPdmFilters()
    filters[kind].projects = ['p1']; filters[kind].professions = ['f1']
    const options = { [kind]: { projects: [{ value: 'p1', label: '项目一' }], professions: [{ value: 'f1', label: '船体' }] } }
    for (const mode of ['summary', 'project', 'profession', 'summary'] as const) {
      filters.groupBy = mode
      const html = await renderComponent('components/pdm/PdmFilterBar', { kind, modelValue: filters, options, status: 'ready' })
      if (mode === 'summary') for (const value of ['每项一张表', '表内明细', '点击查询后更新']) assert.ok(!html.includes(value))
      else {
        const outer = mode === 'project' ? '项目' : '专业', inner = mode === 'project' ? '专业' : '项目'
        assert.ok(html.includes(`${outer}（每项一张表）`))
        assert.ok(html.includes(`${inner}（表内明细）`))
        assert.ok(html.includes(`每个所选${outer}生成一张表，表内按${inner}展开`))
        const kindLabel = kind === 'equipment' ? '设备资料' : '详设图纸'
        assert.ok(html.indexOf(`aria-label="${kindLabel}${outer}"`) < html.indexOf(`aria-label="${kindLabel}${inner}"`))
      }
      assert.ok(html.includes('项目一')); assert.ok(html.includes('船体'))
      assert.deepEqual(filters[kind].projects, ['p1'])
      assert.deepEqual(filters[kind].professions, ['f1'])
    }
  }
})

test('each fixed template keeps its fields and hides the control that switches table types', async () => {
  for (const section of pdmReportSections) {
    const filters = createPdmFilters(); filters.groupBy = section.groupBy
    const html = await renderComponent('components/pdm/PdmFilterBar', { kind: section.kind, fixedGroupBy: section.groupBy, modelValue: filters, status: 'ready' })
    for (const value of ['统计方式', '按项目统计', '按专业统计', '文档类型']) assert.ok(!html.includes(value))
    for (const field of ['时间段', '项目', '专业', '负责人', section.kind === 'equipment' ? '设备等级' : '图纸批次']) assert.ok(html.includes(field))
  }
})

test('query contract keeps both kinds, grouping and explicit empty owner selection', () => {
  const filters = createPdmFilters(); filters.equipment.responsiblePeople = []; filters.groupBy = 'profession'
  const payload = pdmQuery(filters)
  assert.deepEqual(payload.document_kinds, ['equipment', 'drawing'])
  assert.deepEqual(payload.equipment?.responsible_people, [])
  assert.equal(payload.drawing?.responsible_people, null)
  filters.equipment.projects = ['p1']
  filters.equipment.responsiblePeople = Array.from({ length: 1800 }, (_, index) => String(index))
  assert.match(validatePdmFilters(filters), /1800/)
  filters.equipment.responsiblePeople = null
  assert.equal(validatePdmFilters(filters), '')
  assert.deepEqual(pdmQuery(filters).equipment?.projects, ['p1'])
  assert.equal(payload.group_by, 'profession')
  assert.equal(payload.date_basis, 'actual')
  filters.dateBasis = 'plan'
  assert.equal(pdmQuery(filters).date_basis, 'plan')
})

test('global cards load both kinds through a separate request without report filters or dates', async () => {
  const original = globalThis.fetch
  const calls: { url: RequestInfo | URL; options?: RequestInit }[] = []
  const overview = { equipment: totals, drawing: { ...totals, total_rate: 75 } }
  globalThis.fetch = async (url, options) => {
    calls.push({ url, options })
    return new Response(JSON.stringify({ success: true, data: overview }), { headers: { 'Content-Type': 'application/json' } })
  }
  try {
    assert.deepEqual(await getPdmOverview(new AbortController().signal), overview)
    assert.equal(calls.length, 1)
    assert.equal(calls[0].url, '/api/v1/pdm-statistics/overview')
    assert.equal(calls[0].options?.body, undefined)
  } finally { globalThis.fetch = original }
})

test('filter panels display both sets of required fields and source failures', async () => {
  const html = await renderComponent('components/pdm/PdmFilterBar', { modelValue: createPdmFilters(), status: 'error', error: 'PDM连接失败' })
  assert.ok(!html.includes('日期依据'))
  for (const label of ['设备资料', '详设图纸', '资料类型', '详设类型', '设备等级', '设备区域', '是否厂商表', '图纸批次', '图纸区域', '图纸类别', '权重', '负责人', '统计所有数据', '按项目统计', '按专业统计', 'PDM连接失败']) assert.ok(html.includes(label), label)
})

test('option load errors keep the query available only when it has same-scope options', async () => {
  const props = { modelValue: createPdmFilters(), kind: 'equipment', status: 'error', error: '选项刷新失败' }
  const disabled = await renderComponent('components/pdm/PdmFilterBar', props)
  const retained = await renderComponent('components/pdm/PdmFilterBar', { ...props, options: { equipment: { projects: [] } } })
  assert.ok(checkElement(renderedDocument(disabled), 'button[type="submit"]').hasAttribute('disabled'))
  assert.ok(!checkElement(renderedDocument(retained), 'button[type="submit"]').hasAttribute('disabled'))
})
