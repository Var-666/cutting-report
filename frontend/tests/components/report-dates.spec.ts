import assert from 'node:assert/strict'
import { test } from 'vitest'
import { recentTwelveMonthStart, reportToday } from '../../src/api/reportDates.ts'

test('report date is stable in Shanghai, including month rollover', () => {
  assert.equal(reportToday(new Date('2026-08-31T16:00:01Z')), '2026-09-01')
  assert.equal(reportToday(new Date('2026-08-31T15:59:59Z')), '2026-08-31')
})

test('recent twelve-month window includes the selected month and previous eleven months', () => {
  assert.equal(recentTwelveMonthStart('2026-09-11'), '2025-10-01')
  assert.equal(recentTwelveMonthStart('2026-01-31'), '2025-02-01')
})
