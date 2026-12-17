// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { test } from 'vitest'
import AutomationScheduleCards from '@/components/automation/AutomationScheduleCards.vue'
import ReportPeriodPicker from '@/components/reports/ReportPeriodPicker.vue'
import ReportTable from '@/components/reports/ReportTable.vue'
import { renderComponent } from '../../fixtures/vue-component-helpers.mjs'
import {
  formatChineseDate,
  formatChineseDateTime,
  formatChineseMonth,
  formatTableDateValue,
  sortReportPeriods,
} from '@/utils/dateDisplay.ts'

test('table dates share Chinese month, date and date-time formats', () => {
  assert.equal(formatChineseMonth('2026-09'), '2026年09月')
  assert.equal(formatChineseMonth('2026-09-01'), '2026年09月')
  assert.equal(formatChineseMonth('2026-8'), '2026年08月')
  assert.equal(formatChineseMonth('2026-11'), '2026年11月')
  assert.equal(formatTableDateValue('2026-08'), '2026年08月')
  assert.equal(formatChineseMonth(null), '--')
  assert.equal(formatChineseDate('2026-09-01'), '2026年09月01日')
  assert.equal(formatChineseDate('2026-1-2'), '2026年01月02日')
  assert.equal(formatChineseDate('2026-8'), '2026年08月')
  assert.equal(formatChineseDate('2026-11-12'), '2026年11月12日')
  assert.equal(formatChineseDate(null), '--')
  assert.equal(formatChineseDateTime('2026-09-01T08:03:04+08:00'), '2026年09月01日 08:03:04')
  assert.equal(formatChineseDateTime('2026-1-2 3:4:5'), '2026年01月02日 03:04:05')
  assert.equal(formatTableDateValue('2026-09-01 08:03'), '2026年09月01日 08:03:00')
  assert.equal(formatTableDateValue('普通文本'), '普通文本')
  assert.equal(formatTableDateValue(null), '--')
})

test('explicit timestamp display zones convert instants without shifting naive production dates', () => {
  assert.equal(formatChineseDateTime('2026-11-19T02:21:57Z', '--', 'Asia/Shanghai'), '2026年11月19日 10:21:57')
  assert.equal(formatChineseDateTime('2026-11-19T16:21:57+00:00', '--', 'Asia/Shanghai'), '2026年11月20日 00:21:57')
  assert.equal(formatChineseDateTime('2026-11-19T10:21:57+08:00', '--', 'Asia/Shanghai'), '2026年11月19日 10:21:57')
  assert.equal(formatChineseDateTime('2026-11-19 02:21:57', '--', 'Asia/Shanghai'), '2026年11月19日 02:21:57')
  assert.equal(formatChineseDateTime('badZ', '--', 'Asia/Shanghai'), '--')
  assert.equal(formatChineseDateTime(new Date('2026-11-19T02:21:57Z'), '--', 'Asia/Shanghai'), '2026年11月19日 10:21:57')
})

test('report period picker displays the selected date or date range in the shared format', async () => {
  const single = await renderComponent(ReportPeriodPicker, {
    startDate: '2026-11-20', endDate: '2026-11-20', anchorDate: '2026-11-20',
  })
  const selection = (html: string) => new DOMParser().parseFromString(html, 'text/html')
    .querySelector('button[aria-haspopup] .report-period-picker__value')?.textContent?.trim()
  assert.equal(selection(single), '单日 · 2026年11月20日')
  const range = await renderComponent(ReportPeriodPicker, {
    startDate: '2026-11-01', endDate: '2026-11-20', anchorDate: '2026-11-20',
  })
  assert.equal(selection(range), '本月 · 2026年11月01日 至 2026年11月20日')
})

test('report history renders monthly periods with matching two-digit months', async () => {
  const html = await renderComponent(ReportTable, {
    items: ['11', '10', '09', '08'].map(month => ({
      report_id: `month-${month}`, report_type: 'leadership', report_date: `2026-${month}-01`, status: 'completed',
    })),
  })
  for (const month of ['11', '10', '09', '08']) assert.ok(html.includes(`2026年${month}月`))
})

test('report periods can be ordered newest first without mutating API rows', () => {
  const rows = [{ report_date: '2026-07' }, { report_date: '2026-09' }, { report_date: '2026-08' }]
  const sorted = sortReportPeriods(rows, 'desc')
  assert.deepEqual(sorted.map((row) => row.report_date), ['2026-09', '2026-08', '2026-07'])
  assert.deepEqual(rows.map((row) => row.report_date), ['2026-07', '2026-09', '2026-08'])
})

test('daily history and monthly schedule cards render padded dates', async () => {
  const history = await renderComponent(ReportTable, {
    items: [{ report_id: 'daily', report_type: 'workshop', report_date: '2026-09-01', status: 'completed' }],
  })
  assert.ok(history.includes('2026年09月01日'))
  const schedules = await renderComponent(AutomationScheduleCards, {
    schedules: [{ schedule_id: 'monthly', name: '月报', frequency: 'monthly', month_day: 1, enabled: true,
      run_time: '08:00', next_run_at: '2026-09-01T08:00:00+08:00', recipients: [], report_type: 'leadership' }],
    reportLabels: { leadership: '领导月报' }, scheduleLabels: {},
  })
  assert.ok(schedules.includes('每月 01 日 08:00'))
  assert.ok(schedules.includes('2026年09月01日 08:00:00'))
})
