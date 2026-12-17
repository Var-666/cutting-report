// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import type { ReportAnalysis as Analysis } from '@/api/generated/types.gen'
import ReportAnalysis from '@/components/reports/ReportAnalysis.vue'
import { compactAnalysisFactLabel, compactAnalysisFactValue } from '@/utils/analysisFactDisplay.ts'
import { emptyWeldingSummary } from '../../fixtures/type-fixtures'

enableAutoUnmount(afterEach)

const modelResult = {
  mode: 'model', status: 'success', features: '', alerts: '', suggestions: '',
  generated_at: null, cached: false,
} satisfies Partial<Analysis>

test('model text hides internal references and retains cutting values and evidence', async () => {
  const analysis = {
    ...modelResult, data_version: null,
    overview: 'Cutter01电耗 1,234.567 kWh [F001]。Cutter02电耗 12.345 kWh [F899]',
    limitations: ['内部分析边界'],
    facts: [{ id: 'F001', label: '实测电耗', value: '1,234.567', unit: 'kWh', source: '电表' }],
  }
  const wrapper = mount(ReportAnalysis, {
    props: {
      ready: true, loading: false, analysis,
    },
  })
  expect(wrapper.get('h2').text()).toBe('智能分析')
  expect(wrapper.text()).toContain('AI 生成')
  expect(wrapper.get('[aria-labelledby="analysis-conclusion-title"] h3').text()).toBe('20KW切割机电耗 1,234.6 kWh')
  expect(wrapper.text()).toContain('30KW切割机电耗 12.3 kWh')
  expect(wrapper.text()).not.toContain('[F001]')
  expect(wrapper.text()).not.toContain('[F899]')
  expect(wrapper.text()).not.toContain('内部分析边界')
  expect(wrapper.find('sup').exists()).toBe(false)
  expect(wrapper.find('.evidence-list article').exists()).toBe(false)
  await wrapper.get('.analysis-evidence .n-collapse-item__header-main').trigger('click')
  expect(wrapper.findAll('.evidence-list article')).toHaveLength(1)
  expect(wrapper.text()).toContain('F001 · 实测电耗')
  expect(wrapper.text()).toContain('来源：电表')
})

test('welding model text preserves thousandths and hides internal fact IDs', () => {
  const wrapper = mount(ReportAnalysis, {
    props: {
      ready: true, loading: false, showMetrics: false,
      weldingReport: {
        data_version: 'weld-v2', query: { start: '2026-08-18', end: '2026-08-20' }, today: null, daily: [],
        summary: emptyWeldingSummary,
        meta: {
          line_key: 'weld', timezone: 'Asia/Shanghai', calculated_at: '2026-08-21T00:00:00+08:00',
          data_updated_at: {}, devices: [], units: {}, pending_metrics: {}, quality: {},
          unlinked_part_count: 0, ambiguous_part_count: 0, notices: [],
        },
      },
      analysis: { ...modelResult, overview: '区间焊接长度 12.345 m [F002]。汇总已完成 {{F020}}。',
        suggestions: '复核设备记录 F021。', data_version: 'weld-v1',
        facts: [{ id: 'F002', label: '焊接长度', value: '12.345', unit: 'm' }] },
    },
  })
  expect(wrapper.get('[aria-labelledby="analysis-conclusion-title"] h3').text()).toBe('区间焊接长度 12.345 m')
  expect(wrapper.text()).toContain('汇总已完成。')
  expect(wrapper.text()).toContain('复核设备记录')
  expect(wrapper.text()).not.toMatch(/F002|F020|F021/)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="关键指标"]').exists()).toBe(false)
})

test('compound fact values stay compact in metric cards while the detail remains available', () => {
  assert.equal(compactAnalysisFactValue('工程号未填写 984 项，任务较多的日期 1 天'), '工程号未填写 984 项')
  assert.equal(compactAnalysisFactValue('5 项待确认，比上一周期下降 5.6%'), '5 项待确认')
  assert.equal(compactAnalysisFactValue('18,708.5 kWh'), '18,708.5 kWh')
  assert.equal(compactAnalysisFactValue('缺失'), '缺失')
  assert.equal(compactAnalysisFactLabel('工程号与任务较多的日期', '工程号未填写 984 项，任务较多的日期 1 天'), '工程号')
  assert.equal(compactAnalysisFactLabel('待确认任务与数量变化', '5 项待确认，比上一周期下降 5.6%'), '待确认任务')
  assert.equal(compactAnalysisFactLabel('已匹配任务电耗', '18,708.5 kWh'), '已匹配任务电耗')
})
