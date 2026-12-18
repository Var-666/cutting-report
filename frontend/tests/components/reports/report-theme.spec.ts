import assert from 'node:assert/strict'
import { test } from 'vitest'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { NConfigProvider, darkTheme, useThemeVars } from 'naive-ui'
import { reportThemeVariables, uiFontFamily } from '@/theme/reportVariables.ts'
import type { EnergyPeriodReport, TaskEnergyReport } from '@/types/energy'
test('report CSS aliases use actual Naive light/dark surfaces, text, borders and primary contrast', async () => {
  const modes = []
  for (const dark of [false, true]) {
    let vars: ReturnType<typeof useThemeVars>['value'] | undefined
    await renderToString(Vue.createSSRApp({ render: () => Vue.h(NConfigProvider, { theme: dark ? darkTheme : null }, { default: () => Vue.h({ setup() { vars = useThemeVars().value; return () => null } }) }) }))
    assert.ok(vars)
    const aliases = reportThemeVariables(vars)
    assert.equal(aliases['--font-ui'], uiFontFamily)
    assert.equal(aliases['--text-color-1'], vars.textColor1)
    assert.equal(aliases['--theme-table-header-color'], vars.tableHeaderColor)
    assert.equal(aliases['--theme-on-primary-color'], vars.baseColor)
    assert.equal(aliases['--theme-border-radius'], vars.borderRadius)
    assert.ok(Object.values(aliases).every(value => typeof value === 'string' && value.length))
    modes.push(aliases)
  }
  assert.notEqual(modes[0]['--text-color-1'], modes[1]['--text-color-1'])
  assert.notEqual(modes[0]['--theme-input-color'], modes[1]['--theme-input-color'])
  assert.notEqual(modes[0]['--theme-table-header-color'], modes[1]['--theme-table-header-color'])
})

test('energy data module preserves missing-meter values, production-day counts and independent table/chart sorting', async () => {
  const { useEnergyReportData } = await import('@/composables/useEnergyReportData.ts')
  const records = Array.from({ length: 52 }, (_, index) => ({
    task_id: String(index), production_date: index % 2 ? '2026-10-02' : '2026-10-01',
    production_time: `2026-10-02T${String(23 - index % 24).padStart(2, '0')}:00:00`,
    electricity_consumption: index % 2 ? null : 0, gas_consumption: 1, work_time: 60,
    equipment_id: 'Cutter01', project_code: null, ship_no: null, segment_name: null,
    cut_length: null, remark: null, production_end_time: null, energy_note: null, energy_details: {},
    gas_data_status: 'valid', electricity_data_status: index % 2 ? 'missing' : 'valid',
  }))
  const units = { electricity: 'kWh', gas: 'Nm³' }
  const taskDay = Vue.ref<TaskEnergyReport>({
    records, units, report_date: '2026-10-02', equipment_scope: ['Cutter01'], source_task_count: 52,
    energy_coverage_percent: 75, excluded_task_count: 0, energy_notice: '', warning: '', configuration_error: null, energy_connected: false,
    summary: {
      task_count: 4, electricity_record_count: 2, gas_record_count: 4, total_work_time: 240,
      total_gas_consumption: 4, total_electricity_consumption: 0, gas_missing_count: 0,
      electricity_missing_count: 2, estimated_record_count: 0, has_energy_data: true, energy_data_mode: 'meter',
    },
  })
  const channel = { value: null, status: 'missing', label: '缺少读数' }
  const monthlyReport = Vue.ref<EnergyPeriodReport>({
    units, notice: '', source_name: 'fixture', timezone: 'Asia/Shanghai', configuration_error: null,
    energy_connected: false, equipment_scope: ['Cutter01'], parameters: {},
    period_start: '2025-11-01', period_end: '2026-10-30', total_task_count: 0, total_work_time_seconds: 0,
    saved_day_count: 0, elapsed_day_count: 2, calendar_day_count: 2, missing_day_count: 2,
    syncing: true, analysis_source_version: 'fixture',
    summary: { electricity: channel, gas: channel },
    rows: ['2026-09', '2026-10'].map(report_date => ({
      report_date, electricity: channel, gas: channel, task_count: 0, work_time_seconds: 0,
    })),
  })
  const data = useEnergyReportData({ taskDay, monthlyReport, summaryPeriodStart: Vue.ref('2025-11-01'), summaryPeriodEnd: Vue.ref('2026-10-30') })
  assert.equal(data.format(null), '暂未接入')
  assert.equal(data.format(0), '0.0')
  assert.equal(data.energyCoverage.value, 75)
  assert.deepEqual(data.deviceMetricSeries.value.tasks, [26, 26])
  assert.equal(data.taskChartRows.value.length, 50)
  assert.equal(data.taskRows.value.length, 52)
  assert.equal(data.taskRows.value[0].task_id, '0', 'chart sorting must not reorder table/source records')
  assert.equal(data.summaryRows.value[0].report_date, '2026-10')
  assert.equal(data.summaryChartRows.value[0].report_date, '2026-09')
  taskDay.value.energy_connected = true
  assert.equal(data.format(null), '--')
  assert.equal(monthlyReport.value.missing_day_count, 2)
  assert.ok(data.summarySubtitle.value.includes('后台补齐 2 天能耗中'))
})
