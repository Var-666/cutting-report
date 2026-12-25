import type { MarkingReport as Report } from '@/api/generated/types.gen'

const decimal = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const numberText = (value: number | null) => value === null ? '—' : decimal.format(value)
export const stamp = (iso: string) => iso.slice(5, 19).replace('T', ' ')
export function clock(seconds: number, date = false) {
  const iso = new Date(seconds * 1000).toISOString()
  return date ? iso.slice(5, 10) : iso.slice(11, 16)
}

// Vendor timestamps are Shanghai wall times. A UTC scale preserves those labels on any browser.
export function markingReport(source: Report) {
  const tasks = source.tasks.map((t, index) => ({
    // 同一程序可能重复加工，接口没有任务 ID，使用整份报表中的原始序号区分。
    rowKey: `${t.started_at}/${index}`,
    ...t, start: Date.parse(t.started_at + 'Z') / 1000, end: Date.parse(t.finished_at + 'Z') / 1000,
  }))
  const hourly = source.start === source.end
  return { ...source, tasks, hourly, hours: hourly ? byHour(tasks) : [] }
}

export type MarkingReport = ReturnType<typeof markingReport>
export type MarkingTask = MarkingReport['tasks'][number]

function byHour(tasks: Array<{ start: number; end: number; length: number; travel: number | null }>) {
  if (!tasks.length) return []
  const first = Math.floor(Math.min(...tasks.map(t => t.start)) / 3600)
  const last = Math.floor(Math.max(...tasks.map(t => t.end)) / 3600)
  return Array.from({ length: last - first + 1 }, (_, i) => {
    const left = (first + i) * 3600
    const right = left + 3600
    let length = 0
    let travel: number | null = 0
    let seconds = 0
    for (const task of tasks) {
      if (task.end >= left && task.end < right) {
        length += task.length
        travel = travel === null || task.travel === null ? null : travel + task.travel
      }
      seconds += Math.max(0, Math.min(task.end, right) - Math.max(task.start, left))
    }
    return { tick: last - first >= 24 ? clock(left, true) + ' ' + clock(left) : clock(left), length, travel, minutes: seconds / 60 }
  })
}
