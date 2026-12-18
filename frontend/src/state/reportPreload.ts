import { reportPreload, stopReportPreload, generation } from './preloadLifecycle'
import type { User } from '../types/auth'
import { getEnergyDay, getEnergyRange, getEnergyMonthlyRange, getTaskEnergyDay } from '../api/energy.ts'
import { getLeadershipReport, getLeadershipRange, getLatestWorkshopProductionDate, listWorkshopRangeTasks, listWorkshopTasks } from '../api/cutting.ts'
import { recentTwelveMonthStart, reportToday } from '../api/reportDates.ts'
import { getProfileCuttingReport, getProfileCuttingMonthly } from '../api/profileCutting.ts'
import { profileReportQuery, queryDateRange, workshopReportQuery } from '../utils/reportRouteState.ts'
import { getWeldingReport } from '../api/welding.ts'
import { getDeviceId, getDevices } from '../api/deviceContext.ts'
import { selectedLineType } from '../utils/productionLines.ts'
import { weldingProductionQuery } from '../utils/weldingRouteState.ts'

export { reportPreload, stopReportPreload } from './preloadLifecycle'
let completion: Promise<PromiseSettledResult<void>[]> | null = null
const browser: { location?: Location } = globalThis

export function startReportPreload(
  user: User | null,
  { pathname = browser.location?.pathname || '/admin/home' } = {},
) {
  if (!user?.user_id || !['admin', 'worker'].includes(user.role)) {
    stopReportPreload()
    return Promise.resolve([])
  }
  const identity = `${user.role}:${user.user_id}`
  if (identity === reportPreload.identity) return completion
  // Initial warmup must share reads already started when the device became ready.
  if (reportPreload.identity) stopReportPreload()
  reportPreload.identity = identity
  const run = generation
  const today = reportToday()
  const month = today.slice(0, 7)
  const active = () => run === generation
  const lineType = selectedLineType(getDevices(), getDeviceId())
  const routeFilters = Object.fromEntries(new URLSearchParams(browser.location?.search || ''))
  const routePath = pathname.replace(/\/$/, '')
  const weldingReport = /^\/admin\/welding(?:\/(?:home|analysis|reports(?:\/daily)?))?$/.test(routePath)
  const jobs: { key: string; label: string; load: () => Promise<unknown> }[] = []
  const lineId = getDeviceId()
  const enabled = getDevices().some(line => line.id === lineId && line.enabled)
  if (user.role === 'admin' && enabled && lineType === 'welding' && weldingReport) {
    jobs.push({ key: 'welding', label: '焊接报表', load: () =>
      getWeldingReport('workpieces', weldingProductionQuery(routeFilters, today)) })
  }
  if (user.role === 'admin' && enabled && lineType === 'profile_cutting' && routePath === '/admin/profile-cutting/reports') {
    jobs.push({ key: 'profile', label: '型材切割报表', load: () => Promise.all([
      getProfileCuttingReport(lineId, profileReportQuery(routeFilters, today), {}),
      getProfileCuttingMonthly(lineId, today, {}),
    ]) })
  }
  if (lineType === 'cutting' && user.role === 'worker') {
    jobs.push({ key: 'workshop', label: '车间报表', load: async () => {
      const { range, projectName, confirmationStatus, page } = workshopReportQuery(routeFilters, lineId)
      const reportDate = range?.start ?? (await getLatestWorkshopProductionDate(today)).report_date ?? today
      if (active() && getDeviceId() === lineId) return listWorkshopTasks({
        reportDate, sortMode: 'worker', projectName, confirmationStatus, page,
      }, { warmup: true })
    } })
  }
  if (user.role === 'admin' && lineType === 'cutting') {
    const home = routePath === '/admin/cutting/home'
    if (routePath.startsWith('/admin/reports/workshop')) jobs.push({ key: 'workshop', label: '车间报表', load: () => {
      const { range, taskId, projectName, confirmationStatus, page } = workshopReportQuery(routeFilters, lineId)
      return listWorkshopRangeTasks({ startDate: range?.start ?? today, endDate: range?.end ?? today,
        taskId, projectName, confirmationStatus, page })
    } })
    if (home || routePath.startsWith('/admin/reports/leadership')) jobs.push({ key: 'leadership', label: '领导报表', load: () => {
      const range = routePath.startsWith('/admin/reports/leadership') && queryDateRange(routeFilters)
      return range ? Promise.all([getLeadershipReport(month), getLeadershipRange(range.start, range.end)]) : getLeadershipReport(month)
    } })
    if (routePath.startsWith('/admin/reports/equipment')) jobs.push({ key: 'equipment', label: '设备报表', load: async () => {
      const range = queryDateRange(routeFilters, { maxDays: 31 })
      await Promise.all([getEnergyDay(today), range ? getEnergyRange(range.start, range.end) : getTaskEnergyDay(today)])
      if (active()) return getEnergyMonthlyRange(recentTwelveMonthStart(today), today)
    } })
  }
  reportPreload.items = jobs.map(({ key, label }) => ({ key, label, status: 'loading' }))
  // Only warm the current page. Run jobs serially so a refresh never creates a
  // burst of unrelated production, energy and file-database requests.
  completion = (async () => {
    const results: PromiseSettledResult<void>[] = []
    for (const [index, job] of jobs.entries()) {
      if (!active()) break
      try {
        await job.load()
        if (active()) reportPreload.items[index].status = 'ready'
        results.push({ status: 'fulfilled', value: undefined })
      } catch (error) {
        if (active()) reportPreload.items[index].status = 'failed'
        results.push({ status: 'rejected', reason: error })
      }
    }
    return results
  })()
  return completion
}
