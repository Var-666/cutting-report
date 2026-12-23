// @vitest-environment jsdom
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import CuttingAnalysisBrief from '@/components/reports/CuttingAnalysisBrief.vue'
import type { AnalysisBrief, AnalysisDisplay, TaskEnergyReport } from '@/api/generated/types.gen'

enableAutoUnmount(afterEach)

const baseBrief: AnalysisBrief = {
  headline: '本期生产运行整体平稳',
  summary: '本期数据完整。',
  key_metric_ids: [],
  scope: {
    report_type: 'equipment',
    period_mode: 'day',
    line_name: '激光切割 1#',
    period_start: '2026-12-22',
    period_end: '2026-12-22',
    comparison_start: null,
    comparison_end: null,
  },
  findings: [
    { candidate_id: 'C_production', title: '任务与能耗', detail: '共统计 3 项切割任务，电耗均值 25.0 kWh/项。', evidence_ids: [], references: [], reference_count: 0 },
    { candidate_id: 'C_energy_quality', title: '能耗记录', detail: '2 项双表齐全，1 项缺气表。', evidence_ids: [], references: [], reference_count: 0 },
  ],
  actions: [{ candidate_id: 'A_energy', title: '核查缺气表任务', detail: '排查 A301 气表采集状态。' }],
  data_quality: [],
}

test('设备报表单日也能展示逐任务电耗曲线、3项衍生指标、依据计数，且不重复输出小标题', () => {
  const energyReport = {
    report_date: '2026-12-22',
    energy_coverage_percent: 66.7,
    equipment_scope: ['20KW切割机'],
    source_task_count: 3,
    excluded_task_count: 0,
    units: { electricity: 'kWh', gas: 'Nm³' },
    summary: {
      task_count: 3,
      total_work_time: 7200,
      total_electricity_consumption: 75,
      total_gas_consumption: 12,
      electricity_per_work_hour: 37.5,
      gas_per_work_hour: 6,
      electricity_record_count: 3,
      gas_record_count: 2,
      electricity_missing_count: 0,
      gas_missing_count: 1,
    },
    records: [
      { task_id: 'T1', segment_name: 'B204', project_code: 'P1', production_time: '2026-12-22T09:00:00', electricity_consumption: 20, gas_consumption: 5 },
      { task_id: 'T2', segment_name: 'C108', project_code: 'P1', production_time: '2026-12-22T10:30:00', electricity_consumption: 35, gas_consumption: 7 },
      { task_id: 'T3', segment_name: 'A301', project_code: 'P2', production_time: '2026-12-22T13:15:00', electricity_consumption: 20, gas_consumption: null },
    ],
  } as unknown as TaskEnergyReport

  const wrapper = mount(CuttingAnalysisBrief, {
    props: { brief: baseBrief, energyReport, generatedAt: '2026-12-22T14:00:00Z' },
  })
  expect(wrapper.get('.cb-evidence-meta').text()).toBe('依据 3 项任务 · 2 项双表齐全')
  expect(wrapper.get('.cb-trace-title').text()).toContain('逐任务电耗与均值参考（kWh）')
  expect(wrapper.find('.cb-trace-svg').exists()).toBe(true)
  expect(wrapper.findAll('.cb-tm').map(el => el.get('.cb-tm-lbl').text())).toEqual([
    '单位工时电耗',
    '双表齐全率',
    '单任务电耗峰值C108',
  ])
  const memoBodies = wrapper.findAll('.cb-memo-body').map(el => el.findAll('p').map(p => p.text()))
  expect(memoBodies[0]).toEqual(['共统计 3 项切割任务，电耗均值 25.0 kWh/项。'])
  expect(memoBodies[1]).toEqual(['2 项双表齐全，1 项缺气表。'])
})

test('车间报表单日不足 2 天趋势时，自动使用全量任务时长分布绘制曲线', () => {
  const wrapper = mount(CuttingAnalysisBrief, {
    props: {
      brief: { ...baseBrief, scope: { ...baseBrief.scope, report_type: 'workshop' } },
      workshopReport: {
        period_start: '2026-12-22',
        period_end: '2026-12-22',
        item_count: 20,
        confirmed_count: 16,
        pending_count: 4,
        confirmation_rate: 80,
        project_count: 3,
      } as never,
      workshopTrend: [{ report_date: '2026-12-22', task_count: 20, confirmed_count: 16, pending_count: 4, project_count: 3, confirmation_rate: 80 }],
      workshopDuration: [
        { key: 'lt15', label: '15分钟内', count: 3 },
        { key: '15_30', label: '15-30分钟', count: 5 },
        { key: '30_60', label: '30-60分钟', count: 9 },
        { key: '1_2h', label: '1-2小时', count: 3 },
      ],
    },
  })
  expect(wrapper.get('.cb-trace-title').text()).toContain('任务时长分布与均值参考（项）')
  expect(wrapper.find('.cb-trace-svg').exists()).toBe(true)
  expect(wrapper.get('.cb-trace-readout').text()).toContain('30-60分钟')
  expect(wrapper.findAll('.cb-tm').map(el => el.get('.cb-tm-lbl').text())).toEqual([
    '当日任务总量',
    '待确认占比',
    '主要时长档位30-60分钟',
  ])
})

test('领导报表单日不足 2 天时回退展示近 12 个月切割长度对照曲线', () => {
  const wrapper = mount(CuttingAnalysisBrief, {
    props: {
      brief: { ...baseBrief, scope: { ...baseBrief.scope, report_type: 'leadership' } },
      dailyRecords: [{ period_start: '2026-12-22', period_end: '2026-12-22', cut_length_m: 420, groove_length_m: 60 }] as never,
      monthlyRecords: [
        { period_start: '2026-10-01', period_end: '2026-10-31', cut_length_m: 9200, groove_length_m: 1400 },
        { period_start: '2026-11-01', period_end: '2026-11-30', cut_length_m: 11800, groove_length_m: 1900 },
        { period_start: '2026-12-01', period_end: '2026-12-22', cut_length_m: 10500, groove_length_m: 1700 },
      ] as never,
      appliedTotal: { task_count: 12, cut_length_m: 420, groove_length_m: 60, work_time_seconds: 18000 },
    },
  })
  expect(wrapper.get('.cb-trace-title').text()).toContain('近 12 个月切割长度与均值参考（米）')
  expect(wrapper.find('.cb-trace-svg').exists()).toBe(true)
  expect(wrapper.get('.cb-trace-readout').text()).toContain('2026年11月')
})

test('焊接报表单日不足 2 天时按各设备焊接长度绘制对比曲线', () => {
  const wrapper = mount(CuttingAnalysisBrief, {
    props: {
      brief: { ...baseBrief, scope: { ...baseBrief.scope, report_type: 'equipment' } },
      weldingReport: {
        query: { start: '2026-12-22', end: '2026-12-22' },
        data_version: 'v1',
        meta: { analysis_enabled: true },
        today: null,
        summary: { weld_length_m: 180, wrap_length_m: 45, working_hours: 10, output_per_hour: 18, job_count: 24 },
        daily: [{ production_date: '2026-12-22', weld_length_m: 180, involved_part_count: 24 }],
        device_distribution: [
          { device_no: 1, weld_length_m: 50, involved_part_count: 7, job_count: 7 },
          { device_no: 2, weld_length_m: 80, involved_part_count: 10, job_count: 10 },
          { device_no: 3, weld_length_m: 50, involved_part_count: 7, job_count: 7 },
        ],
      } as never,
    },
  })
  expect(wrapper.get('.cb-trace-title').text()).toContain('各设备焊接长度与均值参考（米）')
  expect(wrapper.find('.cb-trace-svg').exists()).toBe(true)
  expect(wrapper.get('.cb-trace-readout').text()).toContain('设备 2')
})

test('有无建议都在主栏保留关键发现，右栏只展示实际的建议', async () => {
  const view = mount(CuttingAnalysisBrief, { props: { brief: { ...baseBrief, actions: [] } } })
  const findings = () => view.get('.cb-main-col [aria-label="关键发现"]')
  const rail = () => view.get('aside[aria-label="建议跟进"]')
  expect(findings().text()).toContain(baseBrief.findings[1].detail)
  expect(rail().text()).toContain('暂无跟进建议')
  expect(rail().text()).not.toContain(baseBrief.findings[1].detail)
  await view.setProps({ brief: baseBrief })
  expect(rail().text()).toContain(baseBrief.actions[0].detail)
  expect(rail().text()).not.toContain('暂无跟进建议')
  expect(findings().text()).toContain(baseBrief.findings[1].detail)
})

test('只有摘要时展示一次，发现和建议分别保留空状态', () => {
  const view = mount(CuttingAnalysisBrief, { props: { brief: { ...baseBrief, findings: [], actions: [] } } })
  expect(view.get('[aria-label="分析摘要"]').text()).toBe(baseBrief.summary)
  expect(view.text().split(baseBrief.summary)).toHaveLength(2)
  expect(view.get('[aria-label="关键发现"]').text()).toContain('未列出关键发现')
  expect(view.get('aside').text()).toContain('暂无跟进建议')
})

test('多条发现保留独立摘要，侧栏只展示建议和生成时间', () => {
  const display: AnalysisDisplay = {
    schema_version: 'analysis-display-v3', profile_id: 'cutting_energy',
    scope: { ...baseBrief.scope, line_name: '激光切割 1#', device_id: 'Cutter01', ongoing: true },
    headline: baseBrief.headline, summary: '当前数据仅覆盖部分任务。',
    actions: [], metric_cards: [],
    findings: baseBrief.findings.map((item, priority) => ({ ...item, metric_ids: [], priority, attention: false })),
    notices: ['周期未结束', '气耗无有效记录', '电耗含插值或估算 2 项', '必选提醒 [F019]'],
    data_quality: ['气耗无有效记录', '只统计有效读数。'],
  }
  const view = mount(CuttingAnalysisBrief, {
    props: { display, generatedAt: '2026-12-22T01:02:03Z' },
  })
  expect(view.get('[aria-label="分析摘要"]').text()).toBe(display.summary)
  const findings = view.get('[aria-label="关键发现"]').text()
  for (const item of display.findings) expect(findings).toContain(item.detail)
  expect(findings).not.toContain(display.summary)
  const rail = view.get('aside')
  expect(rail.text()).toContain('暂无跟进建议')
  expect(rail.get('time').text()).toBe('2026年12月22日 09:02:03')
  expect(rail.find('[aria-label="数据质量"]').exists()).toBe(false)
  expect(rail.find('[aria-label="统计范围"]').exists()).toBe(false)
  expect(rail.find('details').exists()).toBe(false)
  expect(rail.text()).not.toContain('只统计有效读数')
})
