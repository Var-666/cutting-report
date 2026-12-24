import type { AnalysisDisplay, DisplayFinding } from '@/api/generated/types.gen'
import { reportToday } from '@/api/reportDates'
import { clock, numberText, type MarkingReport } from './report'

function finding(id: string, title: string, detail: string, attention = false): DisplayFinding {
  return { candidate_id: id, title, detail, attention, metric_ids: [], evidence_ids: [], priority: 0, reference_count: 0 }
}

export function analyzeMarking(report: MarkingReport) {
  const { start, end, length, travel, seconds, tasks } = report
  if (!tasks.length || length === null) return null
  const display: AnalysisDisplay = {
    schema_version: 'analysis-display-v3', profile_id: 'panel_marking',
    scope: {
      line_name: '华联划线机', device_id: '@marking', report_type: 'panel_marking',
      period_start: start, period_end: end, period_mode: start === end ? 'day' : 'range', ongoing: start <= reportToday() && end >= reportToday(),
    },
    notices: [], metric_cards: [], data_quality: [], summary: '', headline: '', findings: [], actions: [],
  }
  const points = tasks.filter(t => t.seconds > 0).map(t => ({
    tick: (report.hourly ? '' : clock(t.end, true) + ' ') + clock(t.end),
    program: t.program, value: 3600 * t.length / t.seconds,
  }))
  if (!seconds || !points.length) {
    display.headline = '划线长度 ' + numberText(length) + ' m'
    return { display, evidence: '依据 ' + tasks.length + ' 条完工记录' }
  }
  const peak = points.reduce((best, p) => p.value > best.value ? p : best)
  const longest = tasks.reduce((best, t) => (t.travel ?? -1) > (best.travel ?? -1) ? t : best)
  let gap = { start: 0, end: 0, seconds: 0 }
  let previousEnd = tasks[0].end
  for (const task of tasks.slice(1)) {
    if (task.start - previousEnd > gap.seconds) gap = { start: previousEnd, end: task.start, seconds: task.start - previousEnd }
    previousEnd = Math.max(previousEnd, task.end)
  }
  const gapTime = (s: number) => (report.hourly ? '' : clock(s, true) + ' ') + clock(s)
  const section = new Map<string, number>()
  for (const t of tasks) {
    if (!t.ship || !t.section || t.ship === '—' || t.section === '—') continue
    const key = t.ship + ' / ' + t.section
    section.set(key, (section.get(key) ?? 0) + t.length)
  }
  display.headline = `${peak.program} 单位工时产出最高，每小时划线 ${peak.value.toFixed(1)} m`
  if (section.size) {
    const [name, meters] = [...section].sort((a, b) => b[1] - a[1])[0]
    display.findings.push(finding('section', '分段产出', `${name} 划线 ${numberText(meters)} m，在 ${section.size} 个已识别分段中最长。`))
  }
  if (gap.seconds > 0) {
    display.findings.push(finding('gap', '任务间隔', `${gapTime(gap.start)} 至 ${gapTime(gap.end)} 没有任务记录，间隔约 ${Math.round(gap.seconds / 60)} 分钟。仅凭任务起止时间无法判断设备状态。`, true))
    display.actions.push({ candidate_id: 'check_gap', title: '核对任务间隔', detail: '对照排班和设备记录，区分计划休息、待机和故障。按实际开机时间核算稼动率。' })
  }
  if (longest.travel !== null) display.findings.push(finding('travel', '空走行程', `${longest.program} 空走 ${numberText(longest.travel)} m，划线 ${numberText(longest.length)} m。`))
  if (longest.travel) display.actions.push({ candidate_id: 'check_path', title: '比较同类拼板的空走路径', detail: `找出与 ${longest.program} 板型、划线长度相近的程序，比较空走占比，检查是否有可缩短的往返路径。` })
  return {
    display, evidence: `依据 ${tasks.length} 条完工记录 · 已识别 ${section.size} 个分段`,
    trace: { points, average: 3600 * length / seconds, perSheet: length / tasks.length, travelShare: travel !== null && length + travel ? 100 * travel / (length + travel) : null },
  }
}

export type MarkingAnalysis = NonNullable<ReturnType<typeof analyzeMarking>>
