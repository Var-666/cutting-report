// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test } from 'vitest'
import { mount } from '@vue/test-utils'
import type { AnalysisBrief, AnalysisDisplay } from '@/api/generated/types.gen'
import CuttingAnalysisBrief from '@/components/reports/CuttingAnalysisBrief.vue'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'
import { renderComponent } from '../../fixtures/vue-component-helpers.mjs'
import { analysisTaskLocation, analysisReferenceLabel } from '@/utils/analysisReferences.ts'
import type { BusinessReference } from '@/api/generated/types.gen'

function result(html: string): Document {
  return new DOMParser().parseFromString(html, 'text/html')
}

const reference: BusinessReference = { kind: 'task', id: 'real-task-1', label: 'real-task-1', device_id: 'Cutter01', period_start: '2026-08-18', period_end: '2026-08-20', production_date: '2026-08-19' }
const brief = {
  headline: '已有切割记录，确认归属待补齐', summary: '生产记录和人员确认是两个不同的统计口径。', key_metric_ids: [],
  scope: { report_type: 'workshop', device_id: 'Cutter01', line_name: '切割一线', period_start: '2026-08-18', period_end: '2026-08-20', period_mode: 'range' },
  findings: [{ candidate_id: 'C_confirmation', title: '待工人确认', detail: '核对实际完成人后补齐确认，未确认不代表切割未完成。', evidence_ids: ['F004'], references: [reference, ...Array.from({ length: 4 }, (_, i) => ({ ...reference, id: `real-task-${i + 2}`, label: `real-task-${i + 2}` }))], reference_count: 5 }],
  actions: [], data_quality: ['工人工时仅包含已确认记录。'],
} satisfies AnalysisBrief
const analysis = { status: 'success', mode: 'model', overview: '旧适配文本', features: '', alerts: '', suggestions: '', facts: [{ id: 'F004', label: '工人确认率', value: '50.0%', source: '当前报表' }], cached: true, generated_at: '2026-08-20 12:00', data_version: 'v', brief }

test('cutting brief renders dynamic prose and the actual period without fixed KPI cards', async () => {
  const html = await renderComponent(ReportAnalysis, { analysis, ready: true, loading: false })
  assert.ok(html.includes(brief.headline) && html.includes(brief.summary))
  assert.equal(result(html).querySelector('.analysis-mode')?.textContent?.trim(), '已缓存')
  assert.ok(html.includes('2026-08-18 至 2026-08-20'))
  assert.equal(result(html).querySelector('.brief-evidence'), null)
  assert.ok(!html.includes('查看记录（5 项）'))
  assert.ok(!html.includes('real-task-5'))
  assert.ok(!html.includes('核心指标') && !html.includes('建议跟进') && !html.includes('旧适配文本'))
  assert.ok(!html.includes('C_confirmation') && !html.includes('F004'))
})

test('cached cutting brief hides fact IDs from titles, findings and suggestions', async () => {
  const html = await renderComponent(ReportAnalysis, {
    ready: true, loading: false,
    analysis: { ...analysis, brief: {
      ...brief, headline: '切割生产［F001］', summary: '本期有 3 项任务F002。',
      findings: [{ ...brief.findings[0], title: '确认归属【F003】', detail: '核对现场记录 [F004]。' }],
      actions: [{ candidate_id: 'C_confirmation', title: '复核（F005）', detail: '确认人员记录{{F006}}。' }],
    } },
  })
  const text = result(html).querySelector('.cutting-brief')?.textContent || ''
  for (const copy of ['切割生产', '本期有 3 项任务。', '确认归属', '核对现场记录。', '确认人员记录。']) {
    assert.ok(text.includes(copy))
  }
  assert.doesNotMatch(text, /F00[1-6]/)
})

test('task references stay out of the initial brief while retaining business labels and exact navigation', async () => {
  const task = { ...reference, id: '30984', label: '30984', project_code: 'CMYZ0170', program_no: '806C-01.gen' }
  assert.equal(analysisReferenceLabel(task), '程序 806C-01.gen · 工程 CMYZ0170')
  assert.equal(analysisReferenceLabel({ ...task, label: '程序 806C-01.gen · 工程 CMYZ0170 · 分段 806C' }),
    '程序 806C-01.gen · 工程 CMYZ0170 · 分段 806C')
  const html = await renderComponent(CuttingAnalysisBrief, { brief: { ...brief,
    findings: [{ ...brief.findings[0], references: [task], reference_count: 1 }] }, facts: [] })
  assert.ok(!html.includes('806C-01.gen') && !html.includes('CMYZ0170'))
  assert.ok(!html.includes('30984'))
  assert.equal(analysisTaskLocation(task, 'Cutter01')?.query.task, '30984')
})

test('missing task business fields use a readable notice and project names remain unchanged', () => {
  assert.equal(analysisReferenceLabel(reference), '2026-08-19 切割任务（业务信息未填写）')
  assert.equal(analysisReferenceLabel({ ...reference, production_date: null }), '切割任务（业务信息未填写）')
  assert.equal(analysisReferenceLabel({ ...reference, kind: 'project', id: 'P-01', label: 'P-01' }), 'P-01')
})

test('findings and follow-up use separate cards without a records section', async () => {
  const reportBrief = {
    ...brief,
    actions: [{ candidate_id: 'C_confirmation', title: '核对工人确认记录', detail: '向当班人员核对实际完成人。' }],
  }
  const html = await renderComponent(CuttingAnalysisBrief, { brief: reportBrief, facts: analysis.facts })
  assert.ok(html.includes('核对工人确认记录'))
  assert.deepEqual([...result(html).querySelectorAll('.brief-finding h4')].map(node => node.textContent),
    ['本期任务量与周期对比', '确认状态', '周期说明'])
  assert.equal(result(html).querySelectorAll('.brief-action').length, 1)
  assert.equal(result(html).querySelector('.n-collapse'), null)
  assert.ok(!html.includes('查看记录（5 项）'))
  for (const label of ['查看全部关联任务', '查看全部关联记录', '查看关联']) {
    assert.ok(![...result(html).querySelectorAll('button, a')].some(control => control.textContent?.includes(label)))
  }
})

test('empty findings and actions leave no headings or duplicate metrics', async () => {
  const html = await renderComponent(CuttingAnalysisBrief, { brief: { ...brief, findings: [], key_metric_ids: ['F004'] }, facts: analysis.facts })
  assert.ok(!html.includes('关键发现') && !html.includes('建议跟进'))
  assert.ok(!html.includes('工人确认率') && !html.includes('50.0%'))
})

test('leadership retains the period warning without duplicating the KPI area', async () => {
  const scope = { ...brief.scope, report_type: 'leadership', comparison_start: '2026-08-15', comparison_end: '2026-08-17' }
  const project = { ...reference, kind: 'project', id: 'P-01', label: 'P-01' }
  const reportBrief = {
    ...brief, scope, key_metric_ids: ['F001', 'F002', 'F003'],
    findings: [{ ...brief.findings[0], references: [project], reference_count: 1 }],
    data_quality: ['当前统计周期尚未结束，仅作进度参考。'],
  }
  const facts = [
    ['F001', '区间任务数', '5 项'], ['F002', '区间切割长度', '12.0 米'],
    ['F003', '区间切割时长', '01:00:00'], ['F007', '区间坡口长度', '2.0 米'],
  ].map(([id, label, value]) => ({ id, label, value }))
  const html = await renderComponent(CuttingAnalysisBrief, { brief: reportBrief, facts })
  assert.equal(result(html).querySelector('.brief-status')?.textContent, '周期未结束')
  assert.equal(result(html).querySelector('dl'), null)
  assert.ok(!html.includes('区间坡口长度'))
  assert.ok(!html.includes('P-01') && !html.includes('切割长度 8.0 米 · 切割时长 00:30:00'))
})

test('welding shows the date range only for a matching report snapshot', async () => {
  const weldingReport = {
    data_version: 'current', query: { start: '2026-08-18', end: '2026-08-20' }, daily: [],
    summary: { job_count: 4, weld_length_m: 12.3, involved_part_count: 3, working_hours: 1 },
    meta: { notices: ['按作业结束时间计入生产日。'], pending_metrics: {} },
  }
  const input = { ...analysis, brief: null, facts: [], overview: '焊接生产概况。' }
  for (const matches of [true, false]) {
    const html = await renderComponent(ReportAnalysis, {
      analysis: { ...input, data_version: matches ? 'current' : 'old' }, weldingReport, ready: true, loading: false,
    })
    assert.equal(html.includes('焊接作业次数'), false)
    assert.equal(html.includes('2026-08-18 至 2026-08-20'), matches)
    assert.equal(html.includes('历史统计'), !matches)
    assert.ok(html.includes('焊接生产概况'))
  }
})

test('historical welding analysis preserves its conclusion and time without new metrics at the same data version', async () => {
  const html = await renderComponent(ReportAnalysis, {
    analysis: { ...analysis, brief: null, overview: '原有焊接分析', data_version: 'current',
      cache_note: '沿用历史成功分析', facts: [{ label: '原有作业次数', value: '3' }] },
    weldingReport: { data_version: 'current', query: { start: '2026-08-18', end: '2026-08-20' }, daily: [],
      summary: { job_count: 987654321, weld_length_m: 12.3, involved_part_count: 3, working_hours: 1 }, meta: { notices: [] } },
    ready: true, loading: false,
  })
  for (const text of ['原有焊接分析', '2026年08月20日 12:00:00']) assert.ok(html.includes(text), text)
  assert.equal(result(html).querySelector('[title="沿用历史成功分析"]')?.textContent?.trim(), '历史统计')
  assert.ok(!html.includes('原有作业次数') && !html.includes('987654321') && !html.includes('焊接作业次数'))
})

test('legacy welding retains conclusions without repeated indicators and model input', async () => {
  const html = await renderComponent(ReportAnalysis, {
    analysis: { ...analysis, brief: null, data_version: 'current', overview: '区间焊接结论',
      facts: [{ id: 'F001', label: '作业依据', value: '4 次', source: '作业表' }] },
    weldingReport: { data_version: 'current', query: { start: '2026-11-01', end: '2026-11-17' }, daily: [],
      summary: { job_count: 4 }, meta: { notices: ['按结束时间归日'] } },
    ready: true, loading: false,
  })
  assert.ok(!html.includes('aria-label="关键指标"'))
  for (const text of ['区间焊接结论', '2026年08月20日 12:00:00']) assert.ok(html.includes(text), text)
})

test('task navigation preserves real ID and original range and rejects another production line', () => {
  assert.deepEqual(analysisTaskLocation(reference, 'Cutter01'), { name: 'workshop-report', query: { start: '2026-08-18', end: '2026-08-20', task: 'real-task-1', task_line: 'Cutter01' } })
  assert.equal(analysisTaskLocation(reference, 'Cutter02'), null)
  assert.equal(analysisTaskLocation({ ...reference, kind: 'project' }, 'Cutter01'), null)
})

test('welding/historical analysis still renders its four original fields', async () => {
  const html = await renderComponent(ReportAnalysis, { analysis: { ...analysis, brief: null, overview: '焊接概况', features: '工艺结构', alerts: '数据待核对', suggestions: '核对焊接记录' }, loading: false, ready: true })
  for (const text of ['焊接概况', '工艺结构', '数据待核对', '核对焊接记录']) assert.equal(html.split(text).length - 1, 1)
  assert.ok(html.includes('关键发现') && html.includes('建议跟进'))
  assert.equal(result(html).querySelectorAll('.analysis-grid:not(.analysis-followup) article').length, 3)
})

for (const [mode, status] of [['unavailable', 'unavailable'], ['model', 'error']]) {
  test(`unavailable analysis does not claim model success (${mode}/${status})`, async () => {
    const html = await renderComponent(ReportAnalysis, {
      analysis: { ...analysis, brief: null, mode, status, overview: '模型暂不可用。', features: '', alerts: '', suggestions: '', cached: false }, loading: false, ready: true,
    })
    assert.ok(html.includes('智能分析暂不可用'))
    assert.match(html, /class="[^"]*\bunavailable\b[^"]*"/)
    assert.equal(result(html).querySelector('.model'), null)
    for (const label of ['AI 生成', '生产运行分析已完成', '核心指标', '分析结果']) assert.ok(!html.includes(label))
  })
}

test('device display uses finding and action cards without duplicate KPI or technical details', async () => {
  const display: AnalysisDisplay = {
    profile_id: 'cutting_energy', scope: { ...brief.scope, report_type: 'equipment', ongoing: true },
    headline: '部分任务有气耗记录', summary: '完整说明', notices: ['周期未结束'], data_quality: [],
    metric_cards: [{ id: 'gas_consumption', label: '已匹配任务气耗', fact_id: 'F003', priority: 1,
      value: 0, unit: 'Nm³', display_value: '0.0 Nm³', coverage: '3/5 项', status: 'partial', icon: 'wind' }],
    findings: [{ candidate_id: 'C_energy_quality', title: '气耗缺少记录', detail: '合计仅覆盖已匹配任务。',
      priority: 1, evidence_ids: ['F003'], metric_ids: ['gas_consumption'], reference_count: 5, attention: true }],
    actions: [{ candidate_id: 'C_energy_quality', title: '检查仪表', detail: '核对采样记录。' }],
  }
  const wrapper = mount(ReportAnalysis, { props: { loading: false, ready: true, analysis: {
    ...analysis, display, brief: { ...brief, scope: { ...brief.scope, report_type: 'equipment', period_mode: 'range' },
      findings: [{ ...brief.findings[0], candidate_id: 'C_energy_quality' }] },
  } } })
  assert.equal(wrapper.get('h3').text(), display.headline)
  assert.equal(wrapper.find('dl').exists(), false)
  assert.equal(wrapper.find('.n-collapse').exists(), false)
  assert.equal(wrapper.get('.brief-status').text(), '周期未结束')
  assert.equal(wrapper.findAll('.brief-finding').length, 3)
  assert.equal(wrapper.findAll('.brief-finding')[1].text().includes(display.findings[0].detail), true)
  assert.equal(wrapper.get('[aria-label="建议跟进"] .brief-action h4').text(), display.actions[0].title)
  assert.equal(wrapper.find('.brief-finding.brief-tone-warning').exists(), true)
  for (const text of [brief.headline, reference.id, '0.0 Nm³', '分析依据', '模型输入']) {
    assert.ok(!wrapper.text().includes(text))
  }
  wrapper.unmount()
})

test('welding display retains original scope and never fills missing metrics from the legacy payload', async () => {
  const display: AnalysisDisplay = {
    profile_id: 'welding', scope: { ...brief.scope, report_type: 'welding_daily' }, headline: '本期缺少有效作业记录',
    summary: '', metric_cards: [], findings: [], actions: [], data_quality: [], notices: [],
  }
  const wrapper = mount(ReportAnalysis, { props: { loading: false, ready: true, reportVersion: 'new',
    analysis: { ...analysis, brief: null, display } } })
  assert.equal(wrapper.get('h3').text(), display.headline)
  assert.ok(wrapper.get('.brief-period').text().includes('2026-08-18'))
  assert.equal(wrapper.get('.analysis-mode').text(), '历史统计')
  assert.equal(wrapper.find('[aria-label="关键指标"]').exists(), false)
  assert.equal(wrapper.find('[aria-label="关键发现"]').exists(), false)
  wrapper.unmount()
})

test('workshop compares volume, length and duration in the first column without new KPI cards', async () => {
  const display: AnalysisDisplay = {
    profile_id: 'cutting_workshop', scope: { ...brief.scope, report_type: 'workshop' },
    headline: '任务量持平，切割长度增加，用时缩短', summary: '', notices: [], data_quality: [],
    production_comparison: '两期任务量均为 14 项。\n切割长度由 1,120.0 米 增至 1,303.4 米（+16.4%）。\n切割时长由 01:10:00 缩短至 01:04:38（-7.7%）。',
    metric_cards: [{ id: 'task_count', label: '任务数', fact_id: 'F001', priority: 1, trend: 0,
      value: 14, unit: '项', display_value: '14 项', status: 'normal', icon: 'tasks' }],
    findings: [{ candidate_id: 'C_confirmation', title: '工时确认', detail: '12 项已确认，2 项待确认。',
      priority: 1, evidence_ids: ['F005'], metric_ids: [], reference_count: 2, attention: true }],
    actions: [],
  }
  const wrapper = mount(ReportAnalysis, { props: { loading: false, ready: true, analysis: { ...analysis, display } } })
  const cards = wrapper.findAll('.brief-finding')
  assert.equal(cards.length, 3)
  assert.equal(cards[0].get('.brief-card-copy').text(), display.production_comparison)
  assert.equal(cards[0].findAll('.brief-card-copy').length, 1)
  assert.equal(cards[1].get('.brief-card-copy').text(), display.findings[0].detail)
  assert.ok(!wrapper.find('dl').exists())
  await wrapper.setProps({ analysis: { ...analysis, display: { ...display, production_comparison: undefined } } })
  assert.ok(wrapper.findAll('.brief-finding')[0].text().includes('14 项'))
  assert.ok(!wrapper.text().includes('01:10:00'))
  wrapper.unmount()
})

test('new findings keep the selected order and render the period comparison once', () => {
  const display: AnalysisDisplay = {
    schema_version: 'analysis-display-v3', profile_id: 'cutting_standard',
    scope: { ...brief.scope, report_type: 'equipment', ongoing: true },
    headline: '项目增减相抵', summary: '', notices: ['周期未结束'], data_quality: [],
    production_comparison: '本期切割长度 1,020.0 米。', metric_cards: [],
    findings: ['C_mix', 'C_production', 'C_output'].map((candidate_id, index) => ({
      candidate_id, title: ['项目变化', '工作量', '单位时间产出'][index],
      detail: ['海工甲增加 300.0 米。', '两期任务量相同。', '每分钟 17.0 米。'][index],
      priority: index + 1, evidence_ids: [], metric_ids: [], reference_count: 0, attention: false,
    })), actions: [],
  }
  const wrapper = mount(CuttingAnalysisBrief, { props: { display } })
  assert.deepEqual(wrapper.findAll('.brief-finding h4').map(el => el.text()), display.findings.map(item => item.title))
  assert.equal(wrapper.findAll('.brief-finding')[1].findAll('p')[0].text(), display.production_comparison)
  assert.equal(wrapper.text().split('1,020.0').length, 2)
  assert.equal(wrapper.findAll('.brief-notice').length, 1)
  assert.equal(wrapper.find('.brief-followup').exists(), false)
  wrapper.unmount()
})
