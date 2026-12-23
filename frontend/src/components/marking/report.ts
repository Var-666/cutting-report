import { offsetReportDate } from '@/api/reportDates'
import { formatSeconds } from '@/utils/dateDisplay'

export interface MarkingTask {
  ship: string
  section: string
  program: string
  start: number
  end: number
  length: number
  travel: number
}

interface VendorReading {
  length: number
  utilization: number
}

interface TimeSample {
  time: string
  running: number
  idle: number
  error: number
  marking: number
}

export interface MarkingSample {
  timeSample?: TimeSample
  date: string
  asOf: string
  tasks: MarkingTask[]
  daily: Partial<Record<string, VendorReading>>
  month: VendorReading
}

// Synthetic records for the layout. No production paths, operator names or ship identifiers.
export const example: MarkingSample = {
  date: '2026-12-17',
  asOf: '16:05',
  timeSample: { time: '13:31:02', running: 1120, idle: 120, error: 370, marking: 540 },
  tasks: [
    { ship: 'DEMO001', section: 'A01', program: 'A01-ZP1A', start: 29400, end: 34941, length: 235.78, travel: 126.96 },
    { ship: 'DEMO002', section: 'B02', program: 'B02-ZPW2A', start: 40200, end: 41789, length: 115.63, travel: 55.17 },
    { ship: 'DEMO002', section: 'B02', program: 'B02-ZPW1A', start: 48000, end: 50339, length: 98.37, travel: 42.55 },
    { ship: 'DEMO002', section: 'B02', program: 'B02-ZPW3A', start: 52800, end: 55195, length: 94.01, travel: 39.95 },
  ],
  daily: {
    '2026-12-01': { length: 1722.41, utilization: 26.56 },
    '2026-12-14': { length: 965.15, utilization: 35.59 },
    '2026-12-15': { length: 566.8, utilization: 29 },
    '2026-12-16': { length: 846.12, utilization: 38.3 },
    '2026-12-17': { length: 543.79, utilization: 37.23 },
  },
  month: { length: 13683.90, utilization: 31.47 },
}

const decimal = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const numberText = (value: number | null) => value === null ? '—' : decimal.format(value)
export const clock = (seconds: number) => formatSeconds(seconds).slice(0, 5)
export const elapsed = (task: MarkingTask) => task.end - task.start

function equipmentTime(sample: TimeSample) {
  // Marking is part of running. Task elapsed time is a separate measure.
  const powered = sample.running + sample.idle + sample.error
  return { ...sample, powered, utilization: powered > 0 ? 100 * sample.running / powered : null }
}

function byHour(tasks: MarkingTask[]) {
  const first = Math.floor(Math.min(...tasks.map(t => t.start)) / 3600)
  const last = Math.floor(Math.max(...tasks.map(t => t.end)) / 3600)
  const slots = Array.from({ length: last - first + 1 }, (_, i) => {
    const left = (first + i) * 3600
    const right = left + 3600
    let length = 0
    let travel = 0
    let seconds = 0
    for (const task of tasks) {
      if (task.end >= left && task.end < right) {
        length += task.length
        travel += task.travel
      }
      seconds += Math.max(0, Math.min(task.end, right) - Math.max(task.start, left))
    }
    return { tick: clock(left), length, travel, minutes: seconds / 60 }
  })
  return slots
}

export function markingReport(source: MarkingSample, start: string, end: string) {
  const days = []
  for (let d = start; d <= end; d = offsetReportDate(d, 1)) {
    days.push({ date: d, reading: source.daily[d] })
  }
  const includesSample = source.date >= start && source.date <= end
  const timeSample = includesSample && source.timeSample ? equipmentTime(source.timeSample) : null
  const tasks = includesSample ? source.tasks : []
  const fullDetail = start === source.date && end === source.date
  const hours = fullDetail && tasks.length ? byHour(tasks) : []
  const monthStart = source.date.slice(0, 7) + '-01'
  const vendor = start === monthStart && end === source.date ? source.month : start === end ? source.daily[start] : undefined
  const observed = days.flatMap(d => d.reading ? [{ date: d.date, ...d.reading }] : [])
  const length = fullDetail ? tasks.reduce((sum, t) => sum + t.length, 0)
    : vendor?.length ?? (observed.length === days.length ? observed.reduce((sum, d) => sum + d.length, 0) : null)
  const travel = fullDetail ? tasks.reduce((sum, t) => sum + t.travel, 0) : null
  const seconds = fullDetail ? tasks.reduce((sum, t) => sum + elapsed(t), 0) : null
  const utilization = vendor?.utilization ?? null
  const anchor = new Date(monthStart + 'T00:00:00Z')
  const months = Array.from({ length: 12 }, (_, i) => {
    const date = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() - 11 + i, 1))
    return { month: date.toISOString().slice(0, 7), reading: i === 11 ? source.month : null }
  })
  return { start, end, source, tasks, fullDetail, days, hours, months, observed, timeSample, length, travel, seconds, utilization, includesSample }
}

export type MarkingReport = ReturnType<typeof markingReport>
