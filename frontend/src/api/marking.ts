import type { MarkingReport } from './generated/types.gen'
import { reportToday } from './reportDates'
import type { ReportSource } from './reportRequests'

export function markingSource(view: 'overview' | 'monthly' | { start: string; end: string }, period = reportToday()): ReportSource<MarkingReport | null> {
  const query = typeof view === 'string' ? 'view=' + view : new URLSearchParams(view).toString()
  return {
    key: ['marking', query, period],
    source: '/api/v1/marking/report?' + query,
    lineId: '@marking',
  }
}
