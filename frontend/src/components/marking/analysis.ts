import type { AnalysisDisplay, DisplayFinding } from '@/api/generated/types.gen'
import { clock, elapsed, numberText, type MarkingReport } from './report'

function finding(id: string, title: string, detail: string, attention = false): DisplayFinding {
  return { candidate_id: id, title, detail, attention, metric_ids: [], evidence_ids: [], priority: 0, reference_count: 0 }
}

export function analyzeSample(report: MarkingReport) {
  const { observed, start, end, length, travel, seconds, tasks, utilization } = report
  if (!observed.length) return null
  const display: AnalysisDisplay = {
    schema_version: 'analysis-display-v3', profile_id: 'panel_marking',
    scope: {
      line_name: '华联划线机', device_id: 'sample', report_type: 'panel_marking',
      period_start: start, period_end: end, period_mode: start === end ? 'day' : 'range', ongoing: report.includesSample,
    },
    notices: [], metric_cards: [], data_quality: [], summary: '', headline: '', findings: [], actions: [],
  }
  if (!seconds || length === null || travel === null) {
    const peak = observed.reduce((best, d) => d.length > best.length ? d : best)
    display.headline = length === null ? '所选区间的样本不完整，无法推算划线总量' : `区间划线长度为 ${numberText(length)} m`
    display.findings = [
      finding('length', '划线记录', `有记录的 ${observed.length} 天中，${peak.date} 划线长度最高，为 ${numberText(peak.length)} m。`),
      finding('time', '设备工时', utilization === null ? '缺少完整的开机时间，无法计算区间稼动率。' : `厂家稼动率为 ${numberText(utilization)}%，缺少完整工时，无法独立核算。`, true),
      finding('coverage', '明细覆盖', '任务记录未覆盖所选日期，无法统计整个区间的拼板张数和加工时间。'),
    ]
    return { display, evidence: `依据 ${observed.length} 天的样本` }
  }

  const points = tasks.map(t => ({ tick: clock(t.end), program: t.program, value: 3600 * t.length / elapsed(t) }))
  const peak = points.reduce((best, p) => p.value > best.value ? p : best)
  const longest = tasks.reduce((best, t) => t.travel > best.travel ? t : best)
  const gaps = tasks.slice(1).map((t, i) => ({ start: tasks[i].end, end: t.start, seconds: t.start - tasks[i].end }))
  const gap = gaps.sort((a, b) => b.seconds - a.seconds).at(0)
  const section = new Map<string, number>()
  for (const t of tasks) {
    const key = t.ship + ' / ' + t.section
    section.set(key, (section.get(key) ?? 0) + t.length)
  }
  const [name, meters] = [...section].sort((a, b) => b[1] - a[1])[0]
  display.headline = `${peak.program} 单位工时产出最高，每小时划线 ${peak.value.toFixed(1)} m`
  display.findings.push(finding('section', '分段产出', `${name} 划线 ${numberText(meters)} m，在 ${section.size} 个分段中最长。`))
  if (gap && gap.seconds > 0) {
    display.findings.push(finding('gap', '任务间隔', `${clock(gap.start)} 至 ${clock(gap.end)} 没有任务记录，间隔约 ${Math.round(gap.seconds / 60)} 分钟。仅凭任务起止时间无法判断设备状态。`, true))
    display.actions.push({ candidate_id: 'check_gap', title: '核对任务间隔', detail: '对照排班和设备记录，区分计划休息、待机和故障。按实际开机时间核算稼动率。' })
  }
  display.findings.push(finding('travel', '空走行程', `${longest.program} 空走 ${numberText(longest.travel)} m，划线 ${numberText(longest.length)} m。`))
  display.actions.push({ candidate_id: 'check_path', title: '比较同类拼板的空走路径', detail: `找出与 ${longest.program} 板型、划线长度相近的程序，比较空走占比，检查是否有可缩短的往返路径。` })
  return {
    display, evidence: `依据 ${tasks.length} 条完工记录 · ${section.size} 个分段`,
    trace: { points, average: 3600 * length / seconds, perSheet: length / tasks.length, travelShare: length + travel ? 100 * travel / (length + travel) : null },
  }
}

export type MarkingAnalysis = NonNullable<ReturnType<typeof analyzeSample>>
