import type { AlarmIncident, AlarmReport, AlarmStatus } from '../types/alarms'
import { toError } from '../utils/errors'
import { getDevices } from './deviceContext'
import { getAlarmStatus, listAlarmIncidentPage, listAlarmReportPage, listAlarmReports } from './alarms'

export const alarmPageSize = 10

export type CenterReport = AlarmReport & { deviceId: string }

type Batch<T> = { items: T[]; total: number; page: number; page_count: number }
type Monitor = { status: AlarmStatus | null; error: string }

// Each device is already sorted. Refill only the stream that runs out before the requested page.
async function mergePage<T>(
  sources: { monitor: Monitor; batch: Batch<T>; read: (page: number) => Promise<Batch<T>> }[],
  target: number,
  time: (item: T) => string,
  id: (item: T) => string,
) {
  const total = sources.reduce((sum, source) => sum + source.batch.total, 0)
  const page_count = Math.max(1, Math.ceil(total / alarmPageSize))
  const page = Math.min(target, page_count)
  const end = Math.min(total, page * alarmPageSize)
  const streams = sources.map(source => ({ ...source, index: 0 }))
  const items: T[] = []
  for (let i = 0; i < end; i++) {
    const next = streams.filter(s => s.index < s.batch.items.length).sort((a, b) => {
      const left = a.batch.items[a.index]
      const right = b.batch.items[b.index]
      return Date.parse(time(right)) - Date.parse(time(left)) || id(right).localeCompare(id(left))
    }).at(0)
    if (!next) break
    const item = next.batch.items[next.index++]
    if (i >= (page - 1) * alarmPageSize) items.push(item)
    if (i + 1 < end && next.index === next.batch.items.length && next.batch.page < next.batch.page_count) {
      try {
        next.batch = await next.read(next.batch.page + 1)
      } catch (error) {
        const failure = toError(error)
        if (failure.name === 'AbortError') throw failure
        next.monitor.status = null
        next.monitor.error = failure.message
        return null
      }
      next.index = 0
    }
  }
  return { items, total, page, page_count }
}

export async function readAlarmCenter(filters: { status: string; severity: string }, incidentPage: number, reportPage: number, signal: AbortSignal) {
  const machines = getDevices().filter(line => line.enabled && line.type === 'cutting')
  if (!machines.length) throw new Error('没有已启用的切割机')
  const single = machines.length === 1
  const results = await Promise.allSettled(machines.map(async machine => {
    const options = { deviceId: machine.id, signal }
    const readIncidents = (page: number) => listAlarmIncidentPage({
      ...filters, page, pageSize: single ? alarmPageSize : Math.min(100, incidentPage * alarmPageSize),
    }, options)
    const readReports = async (page: number) => {
      const batch = await listAlarmReportPage({
        page, pageSize: single ? alarmPageSize : Math.min(100, reportPage * alarmPageSize),
      }, options)
      return { ...batch, items: batch.items.map(item => ({ ...item, deviceId: machine.id })) }
    }
    const [status, incidents, reports, recent] = await Promise.all([
      getAlarmStatus(options), readIncidents(single ? incidentPage : 1), readReports(single ? reportPage : 1), listAlarmReports({ limit: 50 }, options),
    ])
    return { status, incidents, reports, recent, readIncidents, readReports }
  }))
  const monitors = results.map((result, i) => ({
    machine: machines[i],
    status: result.status === 'fulfilled' ? result.value.status : null,
    error: result.status === 'rejected' ? toError(result.reason).message : '',
  }))
  let available = results.flatMap((result, i) => result.status === 'fulfilled'
    ? [{ ...result.value, monitor: monitors[i] }] : [])
  if (!available.length) throw new Error(monitors[0].error)
  if (single) {
    const { incidents, reports, recent } = available[0]
    return { monitors, incidents, reports, recent }
  }
  let incidents, reports
  do {
    [incidents, reports] = await Promise.all([
      mergePage<AlarmIncident>(available.map(d => ({ monitor: d.monitor, batch: d.incidents, read: d.readIncidents })),
        incidentPage, item => item.first_seen_at, item => item.incident_id),
      mergePage<CenterReport>(available.map(d => ({ monitor: d.monitor, batch: d.reports, read: d.readReports })),
        reportPage, item => item.created_at, item => item.report_id),
    ])
    if (!incidents || !reports) {
      available = available.filter(d => d.monitor.status)
      if (!available.length) throw new Error(monitors[0].error)
    }
  } while (!incidents || !reports)
  const severity_counts: Record<string, number> = {}
  for (const device of available) {
    for (const [key, count] of Object.entries(device.incidents.severity_counts)) {
      severity_counts[key] = (severity_counts[key] || 0) + count
    }
  }
  return {
    monitors, recent: available.flatMap(d => d.recent),
    incidents: {
      ...incidents, severity_counts,
      open_count: available.reduce((sum, d) => sum + d.incidents.open_count, 0),
      all_total: available.reduce((sum, d) => sum + d.incidents.all_total, 0),
    },
    reports: { ...reports, completed_count: available.reduce((sum, d) => sum + d.reports.completed_count, 0) },
  }
}
