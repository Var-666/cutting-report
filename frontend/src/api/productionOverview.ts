import type { ProductionLine } from '../types/devices'
import type { ReportDataMeta } from './generated/types.gen'
import type { LeadershipReport } from '../types/reports'
import { getLeadershipReport } from './cutting.ts'
import { getProfileCuttingMonthly } from './profileCutting.ts'
import { reportToday } from './reportDates.ts'
import { getWeldingReport } from './welding.ts'

export interface OverviewTrendPoint {
  date: string
  value: number | null
}

export interface ProductionOverview {
  metrics: { title: string; value: number | null; unit: string; precision: number }[]
  dailyTrend?: OverviewTrendPoint[]
  trendKind?: 'daily' | 'monthly'
  yearAgoValue?: number | null
  dataAsOf: string | null
  calculatedAt?: string | null
  source?: ReportDataMeta['source']
  timezone: string | null
  stale: boolean
  refreshing: boolean
  refreshFailed: boolean
  empty: boolean
  preparing: boolean
  demo?: boolean
}

function sortedTrend(points: OverviewTrendPoint[]): OverviewTrendPoint[] {
  return [...points].sort((left, right) => left.date.localeCompare(right.date))
}

export function overviewPeriod(month: string) {
  const [year, number] = month.split('-').map(Number)
  return { start: `${month}-01`, end: new Date(Date.UTC(year, number, 0)).toISOString().slice(0, 10) }
}

export function cuttingOverviewFreshness(report: LeadershipReport | null) {
  const meta = report?.meta?.report_data
  const dataAsOf = meta?.data_as_of || report?.snapshot.data_as_of || null
  const stale = meta?.stale ?? report?.snapshot.stale ?? false
  const refreshing = meta?.refreshing ?? report?.snapshot.refreshing ?? false
  const refreshFailed = meta?.refresh_failed ?? false
  return { dataAsOf, stale, refreshing, refreshFailed, preparing: !dataAsOf && (stale || refreshing || refreshFailed), source: meta?.source }
}

export async function getProductionOverview(line: ProductionLine, month: string, signal: AbortSignal, force = false, onPreparing?: () => void, mode: 'read' | 'reload' | 'refresh' | 'poll' = force ? 'poll' : 'read'): Promise<ProductionOverview> {
  if (line.type === 'cutting') {
    const report = await getLeadershipReport(month, { lineId: line.id, signal, mode, onPreparing })
    const total = report.current_month_total
    const freshness = cuttingOverviewFreshness(report)
    const { preparing } = freshness
    const dailyTrend = preparing
      ? []
      : sortedTrend(report.daily_records.map(row => ({ date: row.period_start.slice(0, 10), value: row.cut_length_m })))
    return {
      metrics: [
        { title: '任务数', value: preparing ? null : total.task_count, unit: '项', precision: 0 },
        { title: '切割长度', value: preparing ? null : total.cut_length_m, unit: '米', precision: 2 },
        { title: '加工工时', value: preparing || total.work_time_seconds == null ? null : total.work_time_seconds / 3600, unit: '小时', precision: 2 },
      ],
      dailyTrend,
      trendKind: 'daily',
      yearAgoValue: preparing ? null : report.year_ago_total?.cut_length_m ?? null,
      ...freshness, timezone: null, empty: !preparing && total.task_count === 0,
      demo: report.source_mode === 'demo',
    }
  }
  if (line.type === 'profile_cutting') {
    const report = await getProfileCuttingMonthly(line.id, reportToday(), { signal, mode, onPreparing })
    const total = report.rows.find(row => row.period.slice(0, 7) === month)
    if (!total) throw new Error('本月型材切割汇总暂不可用，请重试。')
    const meta = report.meta.report_data
    const monthlyTrend = sortedTrend(report.rows.map(row => ({ date: row.period.slice(0, 7), value: row.cut_length_m })))
    return {
      metrics: [
        { title: '完工原料', value: total.lot_count, unit: '份', precision: 0 },
        { title: '切割长度', value: total.cut_length_m, unit: '米', precision: 3 },
        { title: '套料零件', value: total.part_count, unit: '件', precision: 0 },
      ],
      dailyTrend: monthlyTrend,
      trendKind: 'monthly',
      dataAsOf: meta.data_as_of || null, source: meta.source, timezone: 'Asia/Shanghai',
      stale: meta.stale, refreshing: meta.refreshing, refreshFailed: meta.refresh_failed,
      empty: total.lot_count === 0, preparing: false,
    }
  }
  const report = await getWeldingReport('daily', { ...overviewPeriod(month), page: 1, page_size: 31 }, signal, force, { lineId: line.id, onPreparing, mode })
  const meta = report.meta.report_data
  const dailyTrend = sortedTrend(report.daily.map(row => ({ date: row.production_date.slice(0, 10), value: row.weld_length_m })))
  return {
    metrics: [
      { title: '作业次数', value: report.summary.job_count, unit: '次', precision: 0 },
      { title: '焊接长度', value: report.summary.weld_length_m, unit: '米', precision: 2 },
      { title: '累计作业用时', value: report.summary.working_hours, unit: '小时', precision: 2 },
    ],
    dailyTrend,
    trendKind: 'daily',
    dataAsOf: meta?.data_as_of || null, calculatedAt: meta ? null : report.meta.calculated_at || null, source: meta?.source, timezone: report.meta.timezone,
    stale: meta?.stale ?? false, refreshing: meta?.refreshing ?? false,
    refreshFailed: meta?.refresh_failed ?? false, empty: report.summary.job_count === 0, preparing: false,
  }
}
