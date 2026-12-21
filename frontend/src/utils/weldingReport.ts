import type { ReportColumn } from '@/types/reportTable'
import { formatChineseDate, formatChineseDateTime } from './dateDisplay'
import type { WeldingJobRow, WeldingReport, WeldingMetrics } from '../types/welding'

const weldingProcesses = [
  ['flat_length_m', '平焊'], ['flat_wrap_length_m', '平焊包角'],
  ['vertical_length_m', '立焊'], ['vertical_wrap_length_m', '立焊包角'], ['unknown_length_m', '未知工艺'],
] as const

export function weldingProcessRows(summary: Partial<WeldingReport['summary']>) {
  return weldingProcesses.map(([key, name]) => ({ key, name, length: summary[key] ?? null }))
}

export function weldingMetricSeries(report: Pick<WeldingReport, 'daily'> | null, key: string) {
  return [...(report?.daily || [])].sort((a, b) => a.production_date.localeCompare(b.production_date))
    .map(row => row[key as keyof WeldingMetrics] ?? null)
}

export const weldingColumnLayout = {
  welding_time: { width: 120, align: 'right' },
  device_no: { className: 'code-column', width: 96, align: 'left' },
  involved_part_count: { width: 112, align: 'right' },
  job_count: { width: 100, align: 'right' },
  weld_length_m: { width: 120, align: 'right' },
  working_hours: { width: 152, align: 'right' },
  end_time: { width: 184, align: 'left' },
  serial_number: { className: 'code-column', width: 200, align: 'left' },
  weld_type_label: { width: 104, align: 'center' },
  project_no: { className: 'code-column', width: 120, align: 'left' },
  project_name: { minWidth: 180, align: 'left' },
  start_time: { width: 184, align: 'left' },
} satisfies Record<string, Pick<ReportColumn, 'width' | 'minWidth' | 'align' | 'className'>>

export function weldingDisplay(value: unknown, key = '', fractionDigits?: number) {
  if (value === null || value === undefined || value === '') return ['completed_part_count', 'arc_rate', 'waiting_time'].includes(key) ? '待核实' : '未记录'
  if (key === 'production_date') return typeof value === 'string' ? formatChineseDate(value, '未记录') : '未记录'
  if (key === 'start_time' || key === 'end_time') {
    return typeof value === 'string' || value instanceof Date ? formatChineseDateTime(value, '未记录') : '未记录'
  }
  if (Array.isArray(value)) return value.join('；') || '—'
  if (typeof value === 'number') {
    if (!/length|hours|count|output|speed|duration|seconds|consumption|rate|welding_time/.test(key)) return String(value)
    const digits = fractionDigits ?? (/count/.test(key) ? 0 : 3)
    return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  }
  return String(value)
}

export function weldingJobDeviceDisplay(row: WeldingJobRow) {
  if (!row.stations || row.stations.length < 2) return weldingDisplay(row.device_no, 'device_no')
  return Array.from(new Set(row.stations.map(station => weldingDisplay(station.device_no, 'device_no')))).join('、')
}

const dailyKpis = [
  ['job_count', '焊接作业次数', '次'],
  ['weld_length_m', '焊接总长度', 'm'],
  ['involved_part_count', '参与焊接工件数', '件'],
  ['working_hours', '累计作业用时', 'h'],
] as const

export function weldingDailyKpis(report: { summary: Partial<WeldingReport['summary']>; meta: WeldingReport['meta'] }) {
  return dailyKpis.map(([key, title, unit]) => {
    const pending = Boolean(report.meta.pending_metrics[key])
    return { key, title, unit, value: pending ? '待核实' : report.summary[key] ?? null, pending }
  })
}
