<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import type { AnalysisBrief, AnalysisDisplay, DistributionItem, ProfileCuttingReport, TaskEnergyReport, WorkshopReportInfo, WorkshopTrend } from '@/api/generated/types.gen'
import type { LeadershipPeriodRecord } from '@/types/reports'
import type { WeldingAnalysisReport } from '@/types/welding'
import { comparisonChange } from '@/utils/comparisonMetrics'
import { stripAnalysisFactIds } from '@/utils/analysisReferences.ts'

type AppliedTotal = {
  task_count: number | null
  cut_length_m: number | null
  groove_length_m: number | null
  work_time_seconds: number | null
}

type TraceDatum = {
  value: number
  tick: string
  peakTag: string
  hoverParts: { prefix: string; strong?: string; mid?: string; strong2?: string; suffix?: string }
}

type TraceMetricCard = {
  label: string
  rightLabel?: string
  value: string
  unit: string
  sub?: string
  barPct?: number
  barTone?: 'amber' | 'teal'
}

type TraceSpec = {
  title: string
  ariaLabel: string
  chart: {
    W: number
    H: number
    pL: number
    pR: number
    pT: number
    base: number
    pts: (TraceDatum & { x: number; y: number })[]
    peak: TraceDatum & { x: number; y: number }
    avgY: number | null
    avgLabel: string
    peakPrefix: string
    peakEmphasis: string
    peakStrong: string
    peakSuffix: string
    lineD: string
    areaD: string
    hits: { i: number; x: number; w: number }[]
    showAllTicks: boolean
  } | null
  metrics: TraceMetricCard[]
}

const props = withDefaults(defineProps<{
  brief?: AnalysisBrief | null
  display?: AnalysisDisplay | null
  dailyRecords?: LeadershipPeriodRecord[]
  monthlyRecords?: LeadershipPeriodRecord[]
  appliedTotal?: AppliedTotal | null
  workshopTrend?: WorkshopTrend[]
  workshopReport?: WorkshopReportInfo | null
  workshopDuration?: DistributionItem[]
  energyReport?: TaskEnergyReport | null
  weldingReport?: WeldingAnalysisReport | null
  profileReport?: ProfileCuttingReport | null
  generatedAt?: string | null
}>(), {
  brief: null,
  display: null,
  dailyRecords: () => [],
  monthlyRecords: () => [],
  appliedTotal: null,
  workshopTrend: () => [],
  workshopReport: null,
  workshopDuration: () => [],
  energyReport: null,
  weldingReport: null,
  profileReport: null,
  generatedAt: null,
})

const content = computed(() => props.display ?? props.brief)
const scope = computed(() => content.value?.scope)

const periodNotice = computed(() => props.display?.scope.ongoing || props.display?.notices.includes('周期未结束')
  || (!props.display && props.brief?.data_quality.some(item => item.includes('当前统计周期尚未结束'))))

const categories = computed(() => {
  switch (props.display?.profile_id ?? scope.value?.report_type) {
    case 'cutting_workshop':
    case 'workshop': return ['本期任务量与周期对比', '确认状态']
    case 'cutting_leadership':
    case 'leadership': return ['规模与对比', '分布与关注']
    case 'cutting_energy':
    case 'equipment': return ['任务与能耗', '表计与覆盖']
    case 'welding': return ['焊接生产特点', '作业记录']
    case 'profile_cutting': return ['套料与完工情况', '设备运行与异常']
    default: return ['本期任务量与周期对比', '切割作业情况']
  }
})

const periodText = computed(() => {
  if (periodNotice.value) return '当前统计周期尚未结束，与上一完整周期的对比仅供参考，不代表最终产出变化。'
  const { comparison_start: start, comparison_end: end } = scope.value ?? {}
  if (start && end) return `本期与 ${start === end ? start : `${start} 至 ${end}`} 的生产记录对比。`
  return '本期没有可比周期，仅分析所选时段内的生产记录。'
})

const comparisonText = computed(() => {
  const display = props.display
  if (!display) return ''
  if (display.production_comparison) return display.production_comparison
  if (!display.profile_id.startsWith('cutting_') || !display.findings.length) return ''
  return ['task_count', 'cut_length', 'work_time'].flatMap(id => {
    const metric = display.metric_cards.find(item => item.id === id)
    if (!metric) return []
    const trend = periodNotice.value ? null : comparisonChange(metric.trend)
    const change = !trend ? '' : trend.direction === 'flat' ? '，与上期持平'
      : `，较上期${trend.direction === 'up' ? '增加' : '减少'} ${trend.value}%`
    return [`${metric.label} ${metric.display_value}${change}。`]
  }).join('\n')
})

const rows = computed(() => {
  const report = content.value
  if (!report || (!report.findings.length && !comparisonText.value)) return []
  if (props.display?.schema_version === 'analysis-display-v3') {
    const display = props.display
    const cards = display.findings.map(finding => ({
      label: stripAnalysisFactIds(finding.title),
      lines: [stripAnalysisFactIds(finding.detail)].filter(Boolean),
      warning: finding.attention,
    }))
    const production = display.findings.findIndex(item => ['C_production', 'C_comparison'].includes(item.candidate_id))
    if (comparisonText.value) {
      if (production !== -1) cards[production].lines.unshift(comparisonText.value)
      else if (cards.length < 3) cards.unshift({ label: categories.value[0], lines: [comparisonText.value], warning: false })
      else cards[0].lines.unshift(comparisonText.value)
    }
    if (cards.length < 2 && display.summary && display.summary !== display.headline) {
      cards.push({ label: '对生产的影响', lines: [display.summary], warning: false })
    }
    if (cards.length < 3) cards.push({ label: '统计范围', lines: [periodText.value], warning: Boolean(periodNotice.value) })
    return cards.map((card, index) => ({ ...card, tone: card.warning ? 'amber' : (['teal', 'amber', 'sky'][index] ?? 'sky') }))
  }
  const [first, second] = categories.value
  const primary = { label: first, tone: 'teal', lines: [] as string[], warning: false }
  const focus = { label: second, tone: 'amber', lines: [] as string[], warning: false }
  if (comparisonText.value) primary.lines.push(comparisonText.value)
  for (const finding of report.findings) {
    const production = ['C_production', 'C_comparison', 'production'].includes(finding.candidate_id)
    const card = production ? primary : focus
    if (('attention' in finding && finding.attention)
      || ['C_confirmation', 'C_energy_quality', 'C_project_missing', 'C_task_quality'].includes(finding.candidate_id)) card.warning = true
    const title = stripAnalysisFactIds(finding.title)
    const detail = stripAnalysisFactIds(finding.detail)
    if (detail) {
      if (detail !== report.headline && !card.lines.includes(detail)) card.lines.push(detail)
    } else if (title && !report.headline.includes(title) && title !== card.label && !card.lines.includes(title)) {
      card.lines.push(title)
    }
  }
  const metrics = props.display?.metric_cards ?? []
  const notices = props.display?.notices.filter(item => item !== '周期未结束') ?? []
  if (scope.value?.report_type === 'workshop' && !focus.lines.length) {
    const rate = metrics.find(metric => metric.id === 'confirmation_rate')?.value
    if (rate === 100) focus.lines.push('本期任务已全部确认，工时已归属到人。')
  }
  if (!primary.lines.length && report.summary) primary.lines.push(stripAnalysisFactIds(report.summary))
  if (!focus.lines.length && !notices.length && report.summary && !comparisonText.value && !primary.lines.includes(report.summary)) {
    focus.lines.push(stripAnalysisFactIds(report.summary))
  }
  focus.lines.push(...notices)
  if (!primary.lines.length) primary.lines.push('当前记录不足以判断任务量的变化。')
  if (!focus.lines.length) focus.lines.push('本期分析未列出其他需要跟进的事项。')
  return [primary, focus, { label: '统计范围', tone: 'sky', lines: [periodText.value], warning: Boolean(periodNotice.value) }]
})

const fmt1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const fmtInt = new Intl.NumberFormat('zh-CN')

function fmtMonthDay(iso: string) {
  return `${iso.slice(5, 7)}月${iso.slice(8, 10)}日`
}

function fmtYearMonth(iso: string) {
  return `${iso.slice(0, 4)}年${iso.slice(5, 7)}月`
}

function fmtShortTime(raw: string | null) {
  if (!raw) return ''
  const match = raw.match(/(\d{2}-\d{2})[T\s](\d{2}:\d{2})/)
  return match ? `${match[1]} ${match[2]}` : raw.slice(0, 10)
}

const inclusivePeriodDays = computed(() => {
  const s = scope.value?.period_start
  const e = scope.value?.period_end
  if (!s || !e) return Math.max(validDaily.value.length, 1)
  const ms = Date.parse(`${e}T00:00:00Z`) - Date.parse(`${s}T00:00:00Z`)
  if (!Number.isFinite(ms) || ms < 0) return Math.max(validDaily.value.length, 1)
  return Math.round(ms / 86_400_000) + 1
})

const svgEl = ref<SVGSVGElement | null>(null)
const svgWidth = ref(680)
const hoveredIndex = ref<number | null>(null)
const traceGradId = `cb-trace-${useId()}`

const traceObserver = typeof ResizeObserver !== 'undefined'
  ? new ResizeObserver(entries => {
    const width = Math.round(entries[0]?.contentRect.width ?? 0)
    if (width >= 260) svgWidth.value = width
  })
  : null

watch(svgEl, el => {
  traceObserver?.disconnect()
  if (el) {
    const rectWidth = Math.round(el.getBoundingClientRect().width)
    if (rectWidth >= 260) svgWidth.value = rectWidth
    traceObserver?.observe(el)
  }
}, { flush: 'post' })

onBeforeUnmount(() => traceObserver?.disconnect())

function smoothPath(pts: { x: number; y: number }[]) {
  if (pts.length < 2) return ''
  let d = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(0, i - 1)]
    const p1 = pts[i]
    const p2 = pts[i + 1]
    const p3 = pts[Math.min(pts.length - 1, i + 2)]
    d += ` C${(p1.x + (p2.x - p0.x) / 6).toFixed(1)},${(p1.y + (p2.y - p0.y) / 6).toFixed(1)} ${(p2.x - (p3.x - p1.x) / 6).toFixed(1)},${(p2.y - (p3.y - p1.y) / 6).toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)}`
  }
  return d
}

function buildChart(
  data: TraceDatum[],
  opts: {
    avg: number | null
    avgLabel: string
    peakEmphasis: (peak: TraceDatum) => string
    peakStrong: (peak: TraceDatum) => string
    peakSuffix: (peak: TraceDatum) => string
    isPercent?: boolean
    showAllTicks?: boolean
  },
): TraceSpec['chart'] {
  if (data.length < 2) return null
  const W = svgWidth.value
  const H = Math.round(Math.min(136, Math.max(92, W * 0.135)))
  const pL = opts.showAllTicks ? 28 : 10
  const pR = opts.showAllTicks ? 28 : 10
  const pT = 22
  const pB = 18
  const pw = W - pL - pR
  const ph = H - pT - pB
  const base = pT + ph
  const vals = data.map(d => d.value)
  const maxV = opts.isPercent
    ? Math.max(...vals, opts.avg ?? 0, 100)
    : Math.max(...vals, opts.avg ?? 0, 1)
  const minV = opts.isPercent
    ? Math.max(0, Math.min(...vals, opts.avg ?? 100) - 12)
    : Math.max(0, Math.min(...vals) * 0.72)
  const span = Math.max(maxV - minV, 1)
  const pts = data.map((item, i) => ({
    ...item,
    x: pL + (i / (data.length - 1)) * pw,
    y: base - ((item.value - minV) / span) * ph,
  }))
  const peakIdx = data.reduce((best, r, i) => (r.value > data[best].value ? i : best), 0)
  const peak = pts[peakIdx]
  const avgY = opts.avg != null ? base - ((opts.avg - minV) / span) * ph : null
  const lineD = smoothPath(pts)
  const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${base} L${pts[0].x.toFixed(1)},${base} Z`
  const half = pw / Math.max(pts.length - 1, 1) / 2
  const hits = pts.map((p, i) => ({ i, x: Math.max(0, p.x - half), w: half * 2 }))
  return {
    W, H, pL, pR, pT, base, pts, peak, avgY,
    avgLabel: opts.avgLabel,
    peakPrefix: '峰值 ',
    peakEmphasis: opts.peakEmphasis(peak),
    peakStrong: opts.peakStrong(peak),
    peakSuffix: opts.peakSuffix(peak),
    lineD, areaD, hits,
    showAllTicks: Boolean(opts.showAllTicks),
  }
}

const validDaily = computed(() => [...props.dailyRecords]
  .filter((row): row is LeadershipPeriodRecord & { cut_length_m: number } => row.cut_length_m != null && Number.isFinite(row.cut_length_m))
  .sort((a, b) => a.period_start.localeCompare(b.period_start)))

const validMonthly = computed(() => [...props.monthlyRecords]
  .filter((row): row is LeadershipPeriodRecord & { cut_length_m: number } => row.cut_length_m != null && Number.isFinite(row.cut_length_m))
  .sort((a, b) => a.period_start.localeCompare(b.period_start)))

const validWorkshopTrend = computed(() => [...props.workshopTrend]
  .filter(row => Number.isFinite(row.confirmation_rate))
  .sort((a, b) => a.report_date.localeCompare(b.report_date)))

const validWeldingDaily = computed(() => [...(props.weldingReport?.daily ?? [])]
  .filter(row => Number.isFinite(row.weld_length_m))
  .sort((a, b) => a.production_date.localeCompare(b.production_date)))

const validWeldingDevices = computed(() => [...(props.weldingReport?.device_distribution ?? [])]
  .filter(row => row.device_no != null && Number.isFinite(row.weld_length_m))
  .sort((a, b) => (a.device_no ?? 0) - (b.device_no ?? 0)))

const validProfileTrend = computed(() => [...(props.profileReport?.trend ?? [])]
  .filter(row => row.activity.utilization != null && Number.isFinite(row.activity.utilization))
  .sort((a, b) => a.period.localeCompare(b.period)))

const energyCoverage = computed(() => {
  const records = props.energyReport?.records ?? []
  let both = 0
  for (const row of records) {
    if (row.electricity_consumption != null && row.gas_consumption != null) both += 1
  }
  const total = records.length
  return { both, total, pct: total > 0 ? (both / total) * 100 : null }
})

const mode = computed<'leadership' | 'workshop' | 'energy' | 'welding' | 'profile' | null>(() => {
  if (props.energyReport) return 'energy'
  if (props.profileReport && (validProfileTrend.value.length || props.profileReport.summary.activity.utilization !== null)) return 'profile'
  if (props.weldingReport && (validWeldingDaily.value.length || validWeldingDevices.value.length || props.weldingReport.summary.job_count > 0)) return 'welding'
  if (props.workshopReport || validWorkshopTrend.value.length) return 'workshop'
  if (validDaily.value.length || validMonthly.value.length || props.appliedTotal) return 'leadership'
  return null
})

const traceSpec = computed<TraceSpec | null>(() => {
  // 1. 设备报表（能耗）：天然逐任务分析，单日/多日均有图
  if (mode.value === 'energy' && props.energyReport) {
    const rep = props.energyReport
    const sorted = [...rep.records].sort((a, b) => (a.production_time ?? '').localeCompare(b.production_time ?? ''))
    const elecRows = sorted.filter(r => r.electricity_consumption != null && Number.isFinite(r.electricity_consumption))
    const gasRows = sorted.filter(r => r.gas_consumption != null && Number.isFinite(r.gas_consumption))
    const useGas = elecRows.length < 2 && gasRows.length >= 2
    const rowsForChart = useGas ? gasRows : elecRows
    const unit = useGas ? (rep.units.gas || 'Nm³') : (rep.units.electricity || 'kWh')
    const metricName = useGas ? '气耗' : '电耗'
    const vals = rowsForChart.map(r => (useGas ? r.gas_consumption : r.electricity_consumption) ?? 0)
    const avgVal = vals.length ? vals.reduce((s, v) => s + v, 0) / vals.length : null
    const sameDay = rowsForChart.length >= 2
      && (rowsForChart[0].production_time ?? '').slice(0, 10) === (rowsForChart[rowsForChart.length - 1].production_time ?? '').slice(0, 10)
    const data: TraceDatum[] = rowsForChart.map((row, idx) => {
      const val = (useGas ? row.gas_consumption : row.electricity_consumption) ?? 0
      const label = row.segment_name?.trim() || row.project_code?.trim() || `任务 #${idx + 1}`
      const rawTime = fmtShortTime(row.production_time)
      const tick = sameDay && rawTime.length > 6 ? rawTime.slice(6) : (rawTime || `#${idx + 1}`)
      const otherVal = useGas ? row.electricity_consumption : row.gas_consumption
      const otherUnit = useGas ? (rep.units.electricity || 'kWh') : (rep.units.gas || 'Nm³')
      const otherName = useGas ? '电耗' : '气耗'
      return {
        value: val,
        tick,
        peakTag: label.length > 10 ? `${label.slice(0, 10)}…` : label,
        hoverParts: {
          prefix: `${label}${rawTime ? ` (${rawTime})` : ''} · ${metricName} `,
          strong: fmt1.format(val),
          mid: ` ${unit}` + (otherVal != null ? ` · ${otherName} ` : ''),
          strong2: otherVal != null ? fmt1.format(otherVal) : undefined,
          suffix: otherVal != null ? ` ${otherUnit}` : '',
        },
      }
    })
    const chart = buildChart(data, {
      avg: avgVal,
      avgLabel: avgVal != null ? `均耗 ${fmt1.format(avgVal)}` : '',
      peakEmphasis: p => p.peakTag,
      peakStrong: p => `${fmt1.format(p.value)} ${unit}`,
      peakSuffix: () => (avgVal != null ? `（均耗 ${fmt1.format(avgVal)} ${unit}）` : ''),
    })

    const summary = rep.summary
    const hours = summary.total_work_time != null && summary.total_work_time > 0 ? summary.total_work_time / 3600 : null
    const perHour = useGas
      ? (summary.gas_per_work_hour ?? (hours != null && summary.total_gas_consumption != null ? summary.total_gas_consumption / hours : null))
      : (summary.electricity_per_work_hour ?? (hours != null && summary.total_electricity_consumption != null ? summary.total_electricity_consumption / hours : null))
    const totalUsed = useGas ? summary.total_gas_consumption : summary.total_electricity_consumption
    const peakItem = rowsForChart.length
      ? rowsForChart.reduce((best, r) => (((useGas ? r.gas_consumption : r.electricity_consumption) ?? 0) > ((useGas ? best.gas_consumption : best.electricity_consumption) ?? 0) ? r : best), rowsForChart[0])
      : null
    const peakVal = peakItem ? ((useGas ? peakItem.gas_consumption : peakItem.electricity_consumption) ?? 0) : null
    const peakName = peakItem ? (peakItem.segment_name?.trim() || peakItem.project_code?.trim() || peakItem.task_id) : ''
    const peakMult = peakVal != null && avgVal != null && avgVal > 0 ? peakVal / avgVal : null

    const metrics: TraceMetricCard[] = []
    if (perHour != null) {
      metrics.push({
        label: `单位工时${metricName}`,
        value: fmt1.format(perHour),
        unit: `${unit}/h`,
        sub: totalUsed != null && hours != null ? `${fmt1.format(totalUsed)} ${unit} ÷ ${fmt1.format(hours)} h` : undefined,
      })
    }
    if (energyCoverage.value.pct != null) {
      metrics.push({
        label: '双表齐全率',
        value: energyCoverage.value.pct.toFixed(1),
        unit: '%',
        sub: `${energyCoverage.value.both} / ${energyCoverage.value.total} 项任务`,
        barPct: Math.min(100, energyCoverage.value.pct),
        barTone: 'teal',
      })
    }
    if (peakVal != null) {
      metrics.push({
        label: `单任务${metricName}峰值`,
        rightLabel: peakName.length > 12 ? `${peakName.slice(0, 12)}…` : peakName,
        value: fmt1.format(peakVal),
        unit,
        sub: avgVal != null && peakMult != null ? `为均耗 ${fmt1.format(avgVal)} ${unit} 的 ${peakMult.toFixed(1)}×` : undefined,
      })
    }
    if (!chart && !metrics.length) return null
    return {
      title: `逐任务${metricName}与均值参考（${unit}）`,
      ariaLabel: `逐任务${metricName}均值与峰值参考图`,
      chart,
      metrics,
    }
  }

  // 2. 车间报表：多日看「确认率趋势」，单日看全量「任务时长分布」
  if (mode.value === 'workshop' && props.workshopReport) {
    const rep = props.workshopReport
    const days = Math.max(inclusivePeriodDays.value, validWorkshopTrend.value.length, 1)
    const avgTasks = rep.item_count / days
    const pendingShare = rep.item_count > 0 ? (rep.pending_count / rep.item_count) * 100 : null
    const avgRate = rep.confirmation_rate ?? (rep.item_count > 0 ? (rep.confirmed_count / rep.item_count) * 100 : null)
    const multiDay = validWorkshopTrend.value.length >= 2

    if (multiDay) {
      const data: TraceDatum[] = validWorkshopTrend.value.map(row => ({
        value: row.confirmation_rate,
        tick: row.report_date.slice(5),
        peakTag: row.report_date.slice(5),
        hoverParts: {
          prefix: `${fmtMonthDay(row.report_date)} · 确认率 `,
          strong: `${row.confirmation_rate.toFixed(1)}%`,
          mid: ' · 已确认 ',
          strong2: `${row.confirmed_count}/${row.task_count}`,
          suffix: ' 项',
        },
      }))
      const chart = buildChart(data, {
        avg: avgRate,
        avgLabel: avgRate != null ? `均值 ${avgRate.toFixed(1)}%` : '',
        peakEmphasis: p => fmtMonthDay(`2000-${p.peakTag}`),
        peakStrong: p => `${p.value.toFixed(1)}%`,
        peakSuffix: () => (avgRate != null ? `（均值 ${avgRate.toFixed(1)}%）` : ''),
        isPercent: true,
      })
      const peakTaskDay = validWorkshopTrend.value.reduce((best, r) => (r.task_count > best.task_count ? r : best), validWorkshopTrend.value[0])
      const peakMult = avgTasks > 0 ? peakTaskDay.task_count / avgTasks : null
      const metrics: TraceMetricCard[] = [
        { label: '日均任务数', value: fmt1.format(avgTasks), unit: '项/日', sub: `${rep.item_count} 项 ÷ ${days} 天` },
      ]
      if (pendingShare != null) {
        metrics.push({ label: '待确认占比', value: pendingShare.toFixed(1), unit: '%', barPct: Math.min(100, pendingShare), barTone: 'amber' })
      }
      metrics.push({
        label: '单日任务峰值',
        rightLabel: fmtMonthDay(peakTaskDay.report_date),
        value: fmtInt.format(peakTaskDay.task_count),
        unit: '项',
        sub: peakMult != null ? `为日均 ${fmt1.format(avgTasks)} 项的 ${peakMult.toFixed(1)}×` : undefined,
      })
      return { title: '区间任务确认率与均值参考（%）', ariaLabel: '区间任务确认率均值与峰值参考图', chart, metrics }
    }

    // 单日车间报表：按全量时长分档分布分析，不再留空
    const buckets = props.workshopDuration
    const totalBucketTasks = buckets.reduce((sum, item) => sum + item.count, 0)
    const avgBucket = buckets.length ? totalBucketTasks / buckets.length : null
    const data: TraceDatum[] = totalBucketTasks > 0 ? buckets.map(bucket => {
      const share = (bucket.count / totalBucketTasks) * 100
      return {
        value: bucket.count,
        tick: bucket.label,
        peakTag: bucket.label,
        hoverParts: {
          prefix: `${bucket.label} · `,
          strong: `${fmtInt.format(bucket.count)} 项`,
          mid: '（占比 ',
          strong2: `${share.toFixed(1)}%`,
          suffix: '）',
        },
      }
    }) : []
    const chart = buildChart(data, {
      avg: avgBucket,
      avgLabel: avgBucket != null ? `档均 ${fmt1.format(avgBucket)}` : '',
      peakEmphasis: p => p.peakTag,
      peakStrong: p => `${fmtInt.format(p.value)} 项`,
      peakSuffix: p => (totalBucketTasks > 0 ? `（占总任务 ${((p.value / totalBucketTasks) * 100).toFixed(1)}%）` : ''),
      showAllTicks: true,
    })
    const peakBucket = buckets.length && totalBucketTasks > 0
      ? buckets.reduce((best, r) => (r.count > best.count ? r : best), buckets[0])
      : null
    const metrics: TraceMetricCard[] = [
      { label: '当日任务总量', value: fmtInt.format(rep.item_count), unit: '项', sub: `已确认 ${rep.confirmed_count} · 待确认 ${rep.pending_count}` },
    ]
    if (pendingShare != null) {
      metrics.push({ label: '待确认占比', value: pendingShare.toFixed(1), unit: '%', barPct: Math.min(100, pendingShare), barTone: 'amber' })
    }
    if (peakBucket) {
      metrics.push({
        label: '主要时长档位',
        rightLabel: peakBucket.label,
        value: fmtInt.format(peakBucket.count),
        unit: '项',
        sub: `占总任务 ${((peakBucket.count / totalBucketTasks) * 100).toFixed(1)}%`,
      })
    }
    if (!chart && !metrics.length) return null
    return { title: '任务时长分布与均值参考（项）', ariaLabel: '任务时长分布与峰值参考图', chart, metrics }
  }

  // 3. 焊接报表：多日看「日焊接长度趋势」，单日看「各设备产出对比」
  if (mode.value === 'welding' && props.weldingReport) {
    const summary = props.weldingReport.summary
    const totalLen = summary.weld_length_m
    const hours = summary.working_hours > 0 ? summary.working_hours : null
    const unitRate = summary.output_per_hour ?? (hours != null && totalLen > 0 ? totalLen / hours : null)
    const wrapShare = totalLen > 0 ? (summary.wrap_length_m / totalLen) * 100 : null
    const multiDay = validWeldingDaily.value.length >= 2

    const metrics: TraceMetricCard[] = []
    if (unitRate != null) {
      metrics.push({
        label: '单位工时产出',
        value: fmt1.format(unitRate),
        unit: 'm/h',
        sub: hours != null ? `${fmt1.format(totalLen)} m ÷ ${fmt1.format(hours)} h` : undefined,
      })
    }
    if (wrapShare != null) {
      metrics.push({ label: '包角焊占比', value: wrapShare.toFixed(1), unit: '%', barPct: Math.min(100, wrapShare), barTone: 'amber' })
    }

    if (multiDay) {
      const days = Math.max(inclusivePeriodDays.value, validWeldingDaily.value.length, 1)
      const avgDaily = totalLen / days
      const data: TraceDatum[] = validWeldingDaily.value.map(row => ({
        value: row.weld_length_m,
        tick: row.production_date.slice(5),
        peakTag: row.production_date.slice(5),
        hoverParts: {
          prefix: `${fmtMonthDay(row.production_date)} · 焊接 `,
          strong: `${fmt1.format(row.weld_length_m)} m`,
          mid: ' · ',
          strong2: `${row.involved_part_count}`,
          suffix: ' 件',
        },
      }))
      const chart = buildChart(data, {
        avg: avgDaily,
        avgLabel: `日均 ${fmt1.format(avgDaily)}`,
        peakEmphasis: p => fmtMonthDay(`2000-${p.peakTag}`),
        peakStrong: p => `${fmt1.format(p.value)} m`,
        peakSuffix: () => `（日均 ${fmt1.format(avgDaily)} m）`,
      })
      const peakDay = validWeldingDaily.value.reduce((best, r) => (r.weld_length_m > best.weld_length_m ? r : best), validWeldingDaily.value[0])
      const mult = avgDaily > 0 ? peakDay.weld_length_m / avgDaily : null
      metrics.push({
        label: '单日产量峰值',
        rightLabel: fmtMonthDay(peakDay.production_date),
        value: fmt1.format(peakDay.weld_length_m),
        unit: '米',
        sub: mult != null ? `为日均 ${fmt1.format(avgDaily)} 米的 ${mult.toFixed(1)}×` : undefined,
      })
      return { title: '区间焊接长度与均值参考（米）', ariaLabel: '区间焊接长度均值与峰值参考图', chart, metrics }
    }

    // 单日焊接：按设备对比产出
    const devices = validWeldingDevices.value
    const avgDev = devices.length ? devices.reduce((s, r) => s + r.weld_length_m, 0) / devices.length : null
    const data: TraceDatum[] = devices.map(row => ({
      value: row.weld_length_m,
      tick: `设备 ${row.device_no}`,
      peakTag: `设备 ${row.device_no}`,
      hoverParts: {
        prefix: `设备 ${row.device_no} · 焊接 `,
        strong: `${fmt1.format(row.weld_length_m)} m`,
        mid: ' · ',
        strong2: `${row.involved_part_count}`,
        suffix: ' 件',
      },
    }))
    const chart = buildChart(data, {
      avg: avgDev,
      avgLabel: avgDev != null ? `机均 ${fmt1.format(avgDev)}` : '',
      peakEmphasis: p => p.peakTag,
      peakStrong: p => `${fmt1.format(p.value)} m`,
      peakSuffix: () => (avgDev != null ? `（机均 ${fmt1.format(avgDev)} m）` : ''),
      showAllTicks: devices.length <= 6,
    })
    if (devices.length) {
      const peakDev = devices.reduce((best, r) => (r.weld_length_m > best.weld_length_m ? r : best), devices[0])
      const mult = avgDev != null && avgDev > 0 ? peakDev.weld_length_m / avgDev : null
      metrics.push({
        label: '单机产量峰值',
        rightLabel: `设备 ${peakDev.device_no}`,
        value: fmt1.format(peakDev.weld_length_m),
        unit: '米',
        sub: avgDev != null && mult != null ? `为机均 ${fmt1.format(avgDev)} 米的 ${mult.toFixed(1)}×` : undefined,
      })
    }
    if (!chart && !metrics.length) return null
    return { title: '各设备焊接长度与均值参考（米）', ariaLabel: '各设备焊接长度均值与峰值参考图', chart, metrics }
  }

  // 4. 型材切割：单日分时段、多日分日（天然全覆盖）
  if (mode.value === 'profile' && props.profileReport) {
    const rep = props.profileReport
    const hourly = rep.granularity === 'hour'
    const fmtBucket = (p: string) => (hourly ? p.slice(11, 16) : p.slice(5, 10))
    const avgUtil = validProfileTrend.value.length
      ? validProfileTrend.value.reduce((s, r) => s + (r.activity.utilization ?? 0), 0) / validProfileTrend.value.length
      : rep.summary.activity.utilization
    const data: TraceDatum[] = validProfileTrend.value.map(row => ({
      value: row.activity.utilization ?? 0,
      tick: fmtBucket(row.period),
      peakTag: fmtBucket(row.period),
      hoverParts: {
        prefix: `${fmtBucket(row.period)} · 稼动率 `,
        strong: `${(row.activity.utilization ?? 0).toFixed(1)}%`,
        mid: ' · 完工 ',
        strong2: `${row.activity.completed_parts}`,
        suffix: ' 件',
      },
    }))
    const chart = buildChart(data, {
      avg: avgUtil,
      avgLabel: avgUtil != null ? `均值 ${avgUtil.toFixed(1)}%` : '',
      peakEmphasis: p => p.peakTag,
      peakStrong: p => `${p.value.toFixed(1)}%`,
      peakSuffix: () => (avgUtil != null ? `（均值 ${avgUtil.toFixed(1)}%）` : ''),
      isPercent: true,
    })
    const peak = rep.trend.length
      ? rep.trend.reduce((best, r) => (r.activity.completed_parts > best.activity.completed_parts ? r : best), rep.trend[0])
      : null
    const metrics: TraceMetricCard[] = []
    if (rep.summary.activity.utilization != null) {
      metrics.push({ label: '采集时段稼动率', value: rep.summary.activity.utilization.toFixed(1), unit: '%', barPct: Math.min(100, rep.summary.activity.utilization), barTone: 'teal' })
    }
    if (rep.summary.activity.coverage != null) {
      metrics.push({ label: '日历覆盖率', value: rep.summary.activity.coverage.toFixed(1), unit: '%', barPct: Math.min(100, rep.summary.activity.coverage), barTone: 'amber' })
    }
    if (peak) {
      metrics.push({
        label: hourly ? '单时段峰值' : '单日峰值',
        rightLabel: fmtBucket(peak.period),
        value: fmtInt.format(peak.activity.completed_parts),
        unit: '件',
        sub: `${peak.lot_count} 份原料${peak.cut_length_m != null ? ` · ${fmt1.format(peak.cut_length_m)} 米` : ''}`,
      })
    }
    if (!chart && !metrics.length) return null
    return {
      title: `${hourly ? '分时段' : '分日'}采集稼动率与均值参考（%）`,
      ariaLabel: '型材切割采集稼动率均值与峰值参考图',
      chart,
      metrics,
    }
  }

  // 5. 领导报表：多日看「日切割长度趋势」，单日回退「近 12 个月趋势对照」
  if (mode.value === 'leadership') {
    const useMonthly = validDaily.value.length < 2 && validMonthly.value.length >= 2
    const series = useMonthly ? validMonthly.value : validDaily.value
    const totalCut = props.appliedTotal?.cut_length_m ?? (validDaily.value.length ? validDaily.value.reduce((s, r) => s + r.cut_length_m, 0) : null)
    const totalGroove = props.appliedTotal?.groove_length_m ?? null
    const totalSec = props.appliedTotal?.work_time_seconds ?? null
    const hours = totalSec != null && totalSec > 0 ? totalSec / 3600 : null
    const unitRate = hours != null && totalCut != null && totalCut > 0 ? totalCut / hours : null
    const grooveShare = totalGroove != null && totalCut != null && totalCut > 0 ? (totalGroove / totalCut) * 100 : null

    const avgRef = useMonthly
      ? (series.length ? series.reduce((s, r) => s + r.cut_length_m, 0) / series.length : null)
      : (totalCut != null && inclusivePeriodDays.value > 0 ? totalCut / inclusivePeriodDays.value : null)
    const data: TraceDatum[] = series.map(row => ({
      value: row.cut_length_m,
      tick: useMonthly ? row.period_start.slice(0, 7) : row.period_start.slice(5),
      peakTag: useMonthly ? row.period_start.slice(0, 7) : row.period_start.slice(5),
      hoverParts: {
        prefix: `${useMonthly ? fmtYearMonth(row.period_start) : fmtMonthDay(row.period_start)} · 切割 `,
        strong: `${fmt1.format(row.cut_length_m)} m`,
        mid: row.groove_length_m != null ? ' · 坡口 ' : '',
        strong2: row.groove_length_m != null ? `${fmt1.format(row.groove_length_m)} m` : undefined,
        suffix: '',
      },
    }))
    const chart = buildChart(data, {
      avg: avgRef,
      avgLabel: avgRef != null ? `${useMonthly ? '月均' : '日均'} ${fmt1.format(avgRef)}` : '',
      peakEmphasis: p => (useMonthly ? fmtYearMonth(`${p.peakTag}-01`) : fmtMonthDay(`2000-${p.peakTag}`)),
      peakStrong: p => `${fmt1.format(p.value)} m`,
      peakSuffix: () => (avgRef != null ? `（${useMonthly ? '月均' : '日均'} ${fmt1.format(avgRef)} m）` : ''),
    })
    const metrics: TraceMetricCard[] = []
    if (unitRate != null) {
      metrics.push({
        label: '单位工时产出',
        value: fmt1.format(unitRate),
        unit: 'm/h',
        sub: totalCut != null && hours != null ? `${fmt1.format(totalCut)} m ÷ ${fmt1.format(hours)} h` : undefined,
      })
    }
    if (grooveShare != null) {
      metrics.push({ label: '坡口长度占比', value: grooveShare.toFixed(1), unit: '%', barPct: Math.min(100, grooveShare), barTone: 'amber' })
    }
    if (series.length) {
      const peak = series.reduce((best, r) => (r.cut_length_m > best.cut_length_m ? r : best), series[0])
      const mult = avgRef != null && avgRef > 0 ? peak.cut_length_m / avgRef : null
      metrics.push({
        label: useMonthly ? '单月产量峰值' : '单日产量峰值',
        rightLabel: useMonthly ? fmtYearMonth(peak.period_start) : fmtMonthDay(peak.period_start),
        value: fmt1.format(peak.cut_length_m),
        unit: '米',
        sub: avgRef != null && mult != null ? `为${useMonthly ? '月均' : '日均'} ${fmt1.format(avgRef)} 米的 ${mult.toFixed(1)}×` : undefined,
      })
    }
    if (!chart && !metrics.length) return null
    return {
      title: useMonthly ? '近 12 个月切割长度与均值参考（米）' : '区间切割长度与均值参考（米）',
      ariaLabel: useMonthly ? '近 12 个月切割长度均值与峰值参考图' : '区间切割长度均值与峰值参考图',
      chart,
      metrics,
    }
  }

  return null
})

const activePoint = computed(() => {
  if (hoveredIndex.value == null || !traceSpec.value?.chart) return null
  return traceSpec.value.chart.pts[hoveredIndex.value] ?? null
})

const evidenceCountText = computed(() => {
  const parts: string[] = []
  if (mode.value === 'energy' && props.energyReport) {
    parts.push(`${props.energyReport.summary.task_count} 项任务`)
    if (energyCoverage.value.total > 0) parts.push(`${energyCoverage.value.both} 项双表齐全`)
  } else if (mode.value === 'profile' && props.profileReport) {
    parts.push(`${props.profileReport.summary.lot_count} 份原料`)
    if (validProfileTrend.value.length) parts.push(`${validProfileTrend.value.length} 个有效时段`)
  } else if (mode.value === 'welding' && props.weldingReport) {
    parts.push(`${props.weldingReport.summary.job_count} 条作业`)
    if (validWeldingDaily.value.length >= 2) parts.push(`${validWeldingDaily.value.length} 个有效日`)
    else if (validWeldingDevices.value.length) parts.push(`${validWeldingDevices.value.length} 台设备`)
  } else if (mode.value === 'workshop' && props.workshopReport) {
    parts.push(`${props.workshopReport.item_count} 项任务`)
    if (props.workshopReport.project_count != null) parts.push(`${props.workshopReport.project_count} 个工程`)
  } else {
    if (props.appliedTotal?.task_count != null) parts.push(`${props.appliedTotal.task_count} 项任务`)
    if (validDaily.value.length) parts.push(`${validDaily.value.length} 个有效日`)
  }
  return parts.length ? `依据 ${parts.join(' · ')}` : ''
})

const footDate = computed(() => props.generatedAt?.slice(0, 10) || scope.value?.period_end || '')
</script>

<template>
  <div v-if="content" class="cb-grid" :class="{ 'is-single': !content.actions.length }">
    <div class="cb-main-col">
      <div class="cb-lead">
        <div v-if="evidenceCountText" class="cb-eyebrow-row">
          <span class="cb-eyebrow">核心结论</span>
          <span class="cb-evidence-meta">{{ evidenceCountText }}</span>
        </div>
        <span v-else class="cb-eyebrow">核心结论</span>
        <h3>{{ stripAnalysisFactIds(content.headline) }}</h3>
        <p v-if="content.summary && content.summary !== content.headline && (!display || !rows.length)" class="cb-summary">
          {{ stripAnalysisFactIds(content.summary) }}
        </p>
      </div>

      <div v-if="traceSpec" class="cb-trace-box">
        <template v-if="traceSpec.chart">
          <div class="cb-trace-head">
            <span class="cb-trace-title"><i aria-hidden="true" />{{ traceSpec.title }}</span>
            <span class="cb-trace-readout">
              <template v-if="activePoint">
                {{ activePoint.hoverParts.prefix }}<strong v-if="activePoint.hoverParts.strong">{{ activePoint.hoverParts.strong }}</strong>{{ activePoint.hoverParts.mid }}<strong v-if="activePoint.hoverParts.strong2">{{ activePoint.hoverParts.strong2 }}</strong>{{ activePoint.hoverParts.suffix }}
              </template>
              <template v-else>
                {{ traceSpec.chart.peakPrefix }}<em>{{ traceSpec.chart.peakEmphasis }}</em> ·
                <strong>{{ traceSpec.chart.peakStrong }}</strong>{{ traceSpec.chart.peakSuffix }}
              </template>
            </span>
          </div>
          <svg
            ref="svgEl"
            class="cb-trace-svg"
            :style="{ height: `${traceSpec.chart.H}px` }"
            :viewBox="`0 0 ${traceSpec.chart.W} ${traceSpec.chart.H}`"
            :aria-label="traceSpec.ariaLabel"
            @mouseleave="hoveredIndex = null"
          >
            <defs>
              <linearGradient :id="traceGradId" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" class="cb-area-stop-top" />
                <stop offset="100%" class="cb-area-stop-bot" />
              </linearGradient>
            </defs>
            <line
              v-if="traceSpec.chart.avgY != null"
              :x1="traceSpec.chart.pL"
              :y1="traceSpec.chart.avgY"
              :x2="traceSpec.chart.W - traceSpec.chart.pR"
              :y2="traceSpec.chart.avgY"
              class="cb-avg-line"
              stroke-dasharray="3 4"
            />
            <path :d="traceSpec.chart.areaD" :fill="`url(#${traceGradId})`" />
            <path :d="traceSpec.chart.lineD" fill="none" class="cb-trace-line" stroke-width="2" stroke-linecap="round" />
            <text
              v-if="traceSpec.chart.avgY != null && traceSpec.chart.avgLabel"
              :x="traceSpec.chart.pL"
              :y="traceSpec.chart.avgY - 5"
              class="cb-svg-muted cb-avg-label"
            >
              {{ traceSpec.chart.avgLabel }}
            </text>
            <line
              v-if="activePoint"
              :x1="activePoint.x"
              :y1="traceSpec.chart.pT"
              :x2="activePoint.x"
              :y2="traceSpec.chart.base"
              class="cb-cursor-line"
              stroke-dasharray="2 3"
            />
            <line
              :x1="traceSpec.chart.peak.x"
              :y1="traceSpec.chart.peak.y"
              :x2="traceSpec.chart.peak.x"
              :y2="traceSpec.chart.base"
              class="cb-peak-stem"
              stroke-dasharray="2 3"
            />
            <circle :cx="traceSpec.chart.peak.x" :cy="traceSpec.chart.peak.y" r="4" class="cb-peak-dot" stroke-width="2" />
            <text :x="traceSpec.chart.peak.x" :y="traceSpec.chart.peak.y - 9" text-anchor="middle" class="cb-peak-label">
              {{ traceSpec.chart.peak.peakTag }}
            </text>
            <template v-if="traceSpec.chart.showAllTicks">
              <text
                v-for="(pt, idx) in traceSpec.chart.pts"
                :key="idx"
                :x="pt.x"
                :y="traceSpec.chart.H - 2"
                text-anchor="middle"
                class="cb-svg-muted"
              >
                {{ pt.tick }}
              </text>
            </template>
            <template v-else>
              <text :x="traceSpec.chart.pts[0].x" :y="traceSpec.chart.H - 2" text-anchor="start" class="cb-svg-muted">
                {{ traceSpec.chart.pts[0].tick }}
              </text>
              <text :x="traceSpec.chart.pts[traceSpec.chart.pts.length - 1].x" :y="traceSpec.chart.H - 2" text-anchor="end" class="cb-svg-muted">
                {{ traceSpec.chart.pts[traceSpec.chart.pts.length - 1].tick }}
              </text>
            </template>
            <rect
              v-for="hit in traceSpec.chart.hits"
              :key="hit.i"
              :x="hit.x"
              y="0"
              :width="hit.w"
              :height="traceSpec.chart.H"
              fill="transparent"
              @mouseenter="hoveredIndex = hit.i"
            />
          </svg>
        </template>

        <div v-if="traceSpec.metrics.length" class="cb-metrics" aria-label="关键衍生指标">
          <div v-for="metric in traceSpec.metrics" :key="metric.label" class="cb-tm">
            <div class="cb-tm-lbl">
              <span>{{ metric.label }}</span>
              <span v-if="metric.rightLabel">{{ metric.rightLabel }}</span>
            </div>
            <div class="cb-tm-val">{{ metric.value }}<small>{{ metric.unit }}</small></div>
            <div v-if="metric.barPct != null" class="cb-tm-bar" :class="{ 'is-teal': metric.barTone === 'teal' }">
              <i :style="{ width: `${metric.barPct}%` }" />
            </div>
            <div v-if="metric.sub" class="cb-tm-sub">{{ metric.sub }}</div>
          </div>
        </div>
      </div>

      <div v-if="rows.length" class="cb-memo" aria-label="关键发现">
        <div v-for="row in rows" :key="row.label" class="cb-memo-row" :class="{ 'is-warn': row.warning }">
          <span class="cb-memo-key" :class="row.tone"><i aria-hidden="true" />{{ row.label }}</span>
          <div class="cb-memo-body">
            <p v-for="line in row.lines" :key="line">{{ line }}</p>
          </div>
        </div>
      </div>
    </div>

    <aside v-if="content.actions.length" class="cb-rail" aria-label="建议跟进">
      <div class="cb-rail-head">
        <span class="cb-rail-title">建议跟进</span>
        <span class="cb-rail-count">{{ content.actions.length }}</span>
      </div>
      <div class="cb-steps">
        <div v-for="(action, index) in content.actions" :key="index" class="cb-step">
          <span class="cb-step-num">{{ String(index + 1).padStart(2, '0') }}</span>
          <div class="cb-step-body">
            <strong>{{ stripAnalysisFactIds(action.title) }}</strong>
            <p v-if="action.detail !== action.title">{{ stripAnalysisFactIds(action.detail) }}</p>
          </div>
        </div>
      </div>
      <div class="cb-rail-foot">
        <span>基于已核对报表数据生成</span>
        <span v-if="footDate">{{ footDate }}</span>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.cb-grid {
  --cb-card: light-dark(#ffffff, #1c1c1f);
  --cb-tfoot: light-dark(#f9fafb, #222226);
  --cb-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --cb-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --cb-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --cb-fg: light-dark(#111827, #f3f3f5);
  --cb-fg-2: light-dark(#374151, #d4d4d8);
  --cb-fg-3: light-dark(#525866, #9ca3af);
  --cb-teal: light-dark(#0d9488, #2dd4bf);
  --cb-teal-text: light-dark(#0f766e, #5eead4);
  --cb-amber: light-dark(#d97706, #f59e0b);
  --cb-amber-text: light-dark(#b45309, #fbbf24);
  --cb-sky: light-dark(#0ea5e9, #38bdf8);

  display: grid;
  grid-template-columns: minmax(0, 1.52fr) minmax(290px, 0.88fr);
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums lining-nums;
}
.cb-grid.is-single { grid-template-columns: 1fr; }

.cb-main-col {
  padding: 20px 22px 18px;
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
}
.cb-lead { display: flex; flex-direction: column; gap: 6px; }
.cb-eyebrow-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.cb-eyebrow { font-size: 12px; font-weight: 600; color: var(--cb-teal-text); }
.cb-evidence-meta { font-size: 12px; color: var(--cb-fg-3); }
.cb-lead h3 { margin: 0; font-size: clamp(18px, 1.2cqi, 22px); font-weight: 650; line-height: 1.5; letter-spacing: -0.015em; color: var(--cb-fg); }
.cb-summary { margin: 2px 0 0; font-size: 13px; line-height: 1.65; color: var(--cb-fg-2); }

.cb-trace-box {
  border-radius: 10px;
  padding: 12px 14px 10px;
  background: var(--cb-tfoot);
  border: 1px solid var(--cb-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.cb-trace-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; font-size: 12px; }
.cb-trace-title { color: var(--cb-fg-2); font-weight: 600; display: inline-flex; align-items: center; gap: 6px; }
.cb-trace-title i { width: 6px; height: 6px; border-radius: 99px; background: var(--cb-teal); }
.cb-trace-readout { color: var(--cb-fg-3); font-weight: 500; }
.cb-trace-readout strong { color: var(--cb-fg); font-weight: 650; margin: 0 2px; }
.cb-trace-readout em { font-style: normal; color: var(--cb-amber-text); font-weight: 600; }
.cb-trace-svg { width: 100%; height: 92px; display: block; overflow: visible; }
.cb-area-stop-top { stop-color: var(--cb-teal); stop-opacity: .18; }
.cb-area-stop-bot { stop-color: var(--cb-teal); stop-opacity: 0; }
.cb-avg-line { stroke: var(--cb-border-strong); stroke-width: 1; }
.cb-cursor-line { stroke: var(--cb-border-strong); stroke-width: 1; }
.cb-trace-line { stroke: var(--cb-teal); }
.cb-peak-stem { stroke: var(--cb-amber); stroke-opacity: .45; stroke-width: 1; }
.cb-peak-dot { fill: var(--cb-card); stroke: var(--cb-amber); }
.cb-peak-label { font-size: 12px; font-weight: 600; fill: var(--cb-amber-text); }
.cb-svg-muted { font-size: 12px; fill: var(--cb-fg-3); }
.cb-avg-label { paint-order: stroke; stroke: var(--cb-tfoot); stroke-width: 4px; stroke-linejoin: round; }

.cb-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); padding-top: 8px; border-top: 1px solid var(--cb-border); }
.cb-tm { padding: 10px 16px 2px 0; display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cb-tm + .cb-tm { padding-left: 16px; border-left: 1px solid var(--cb-border); }
.cb-tm-lbl { font-size: 12px; color: var(--cb-fg-3); font-weight: 500; display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.cb-tm-val { display: flex; align-items: baseline; gap: 5px; font-size: clamp(20px, 1.45cqi, 26px); font-weight: 660; letter-spacing: -0.02em; color: var(--cb-fg); line-height: 1.15; white-space: nowrap; }
.cb-tm-val small { font-size: 12.5px; font-weight: 500; color: var(--cb-fg-3); }
.cb-tm-sub { font-size: 12px; color: var(--cb-fg-3); }
.cb-tm-bar { height: 4px; border-radius: 99px; background: var(--cb-slot); overflow: hidden; margin-top: 3px; max-width: 140px; }
.cb-tm-bar i { display: block; height: 100%; border-radius: 99px; background: var(--cb-amber); }
.cb-tm-bar.is-teal i { background: var(--cb-teal); }

.cb-memo { display: flex; flex-direction: column; }
.cb-memo-row { display: grid; grid-template-columns: 152px minmax(0, 1fr); gap: 16px; padding: 11px 0; align-items: baseline; }
.cb-memo-row + .cb-memo-row { border-top: 1px solid var(--cb-border); }
.cb-memo-key { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; font-weight: 600; color: var(--cb-fg-2); white-space: nowrap; }
.cb-memo-key i { width: 6px; height: 6px; border-radius: 99px; flex-shrink: 0; }
.cb-memo-key.teal i { background: var(--cb-teal); }
.cb-memo-key.amber i { background: var(--cb-amber); }
.cb-memo-key.sky i { background: var(--cb-sky); }
.cb-memo-row.is-warn .cb-memo-key { color: var(--cb-amber-text); }
.cb-memo-body { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cb-memo-body p { margin: 0; font-size: 13px; line-height: 1.65; color: var(--cb-fg-2); white-space: pre-wrap; }

.cb-rail {
  background: var(--cb-tfoot);
  border-left: 1px solid var(--cb-border);
  padding: 20px 20px 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.cb-rail-head { display: flex; align-items: center; justify-content: space-between; }
.cb-rail-title { font-size: 13px; font-weight: 650; color: var(--cb-fg); }
.cb-rail-count {
  font-size: 12px;
  font-weight: 600;
  color: var(--cb-fg-3);
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  border-radius: 99px;
  background: var(--cb-slot);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.cb-steps { display: flex; flex-direction: column; flex: 1; }
.cb-step { padding: 12px 0; display: grid; grid-template-columns: 24px minmax(0, 1fr); gap: 11px; align-items: start; }
.cb-step + .cb-step { border-top: 1px solid var(--cb-border); }
.cb-step-num {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: var(--cb-card);
  border: 1px solid var(--cb-border-strong);
  color: var(--cb-fg-2);
  font-family: ui-monospace, 'SF Mono', Menlo, monospace;
  font-size: 12px;
  font-weight: 600;
  display: grid;
  place-items: center;
  margin-top: 1px;
}
.cb-step-body { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cb-step-body strong { font-size: 13.5px; font-weight: 600; color: var(--cb-fg); line-height: 1.4; }
.cb-step-body p { margin: 0; font-size: 12.5px; line-height: 1.58; color: var(--cb-fg-2); }
.cb-rail-foot {
  padding-top: 11px;
  border-top: 1px solid var(--cb-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--cb-fg-3);
}

@container analysis-panel (min-width: 1520px) {
  .cb-grid { grid-template-columns: minmax(0, 1.45fr) minmax(360px, 0.92fr); }
  .cb-main-col { padding: 24px 28px 22px; gap: 20px; }
  .cb-trace-box { padding: 14px 18px 12px; gap: 8px; }
  .cb-rail { padding: 24px 26px 18px; }
  .cb-memo-body p { font-size: 13.5px; }
  .cb-step-body strong { font-size: 14px; }
  .cb-step-body p { font-size: 13px; }
}
@container analysis-panel (max-width: 900px) {
  .cb-grid { grid-template-columns: 1fr; }
  .cb-rail { border-left: 0; border-top: 1px solid var(--cb-border); }
}
@container analysis-panel (max-width: 600px) {
  .cb-metrics { grid-template-columns: 1fr; }
  .cb-tm { padding: 10px 0; }
  .cb-tm + .cb-tm { padding-left: 0; border-left: 0; border-top: 1px solid var(--cb-border); }
  .cb-memo-row { grid-template-columns: 1fr; gap: 4px; }
}
</style>
