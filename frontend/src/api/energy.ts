import { getDeviceId } from '../state/deviceContext'
import type { EnergyDayReport, EnergyMonthReport, EnergyPeriodReport, EnergyRangeReport, TaskEnergyReport } from '../types/energy'
import type { ReadOptions } from '../types/api'
import { reportCache } from './reportCache.ts'
import { readReport } from './reportRequests.ts'
import { reportToday } from './reportDates.ts'
import { request } from './client.ts'


export function getEnergyRange(startDate: string, endDate: string, options: ReadOptions<EnergyRangeReport> = {}) {
  const { key, source, lineId } = energyRangeSource(startDate, endDate)
  return readReport<EnergyRangeReport>(key, source, { ...options, cacheScope: lineId })
}

export function energyRangeSource(startDate: string, endDate: string) {
  const query = new URLSearchParams({ start_date: startDate, end_date: endDate })
  return { key: ['energy', 'range', query.toString()], source: `/api/v1/energy-report/range?${query}`, lineId: getDeviceId() }
}

export function getEnergyDay(reportDate = '', { force = false, signal, mode, onPreparing }: ReadOptions = {}) {
  reportDate ||= reportToday()
  const query = new URLSearchParams()
  if (reportDate) query.set('report_date', reportDate)
  return readReport(['energy', 'day', reportDate], async (sharedSignal, refresh, lineId) => {
    const selected = new URLSearchParams(query)
    if (refresh) selected.set('refresh', 'true')
    const data = await request<EnergyDayReport>(`/api/v1/energy-report/day?${selected}`, { signal: sharedSignal, headers: { 'X-Production-Line': lineId } })
    if (!sharedSignal.aborted) reportCache.invalidate('energy', 'month', reportDate.slice(0, 7))
    if (!sharedSignal.aborted) reportCache.invalidate('energy', 'monthly-range')
    return data
  }, { signal, mode: mode ?? (force ? 'refresh' : 'read'), onPreparing })
}

export function getTaskEnergyDay(reportDate = '', options: ReadOptions<TaskEnergyReport> = {}) {
  reportDate ||= reportToday()
  const { key, source, lineId } = taskEnergyDaySource(reportDate)
  return readReport<TaskEnergyReport>(key, source, { ...options, cacheScope: lineId })
}

export function taskEnergyDaySource(reportDate: string) {
  const query = new URLSearchParams({ report_date: reportDate })
  return { key: ['energy', 'tasks', reportDate], source: `/api/v1/energy-report/tasks?${query}`, lineId: getDeviceId() }
}

export function getEnergyMonth(reportMonth: string, options: ReadOptions<EnergyMonthReport> = {}) {
  const query = new URLSearchParams({ report_month: reportMonth })
  return readReport<EnergyMonthReport>(['energy', 'month', reportMonth], `/api/v1/energy-report/month?${query}`, options)
}

export function getEnergyMonthlyRange(startDate: string, endDate: string, options: ReadOptions<EnergyPeriodReport> = {}) {
  const { key, source, lineId } = energyMonthlyRangeSource(startDate, endDate)
  return readReport<EnergyPeriodReport>(key, source, { ...options, cacheScope: lineId })
}

export function energyMonthlyRangeSource(startDate: string, endDate: string) {
  const query = new URLSearchParams({ start_date: startDate, end_date: endDate })
  return { key: ['energy', 'monthly-range', query.toString()], source: `/api/v1/energy-report/monthly-range?${query}`, lineId: getDeviceId() }
}
