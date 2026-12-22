<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import type { AnalysisBrief, AnalysisDisplay, ProfileCuttingReport, WorkshopReportInfo, WorkshopTrend } from '@/api/generated/types.gen'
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

const props = withDefaults(defineProps<{
  brief?: AnalysisBrief | null
  display?: AnalysisDisplay | null
  dailyRecords?: LeadershipPeriodRecord[]
  appliedTotal?: AppliedTotal | null
  workshopTrend?: WorkshopTrend[]
  workshopReport?: WorkshopReportInfo | null
  weldingReport?: WeldingAnalysisReport | null
  profileReport?: ProfileCuttingReport | null
  generatedAt?: string | null
}>(), {
  brief: null,
  display: null,
  dailyRecords: () => [],
  appliedTotal: null,
  workshopTrend: () => [],
  workshopReport: null,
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
    case 'cutting_energy': return ['本期任务量与周期对比', '能耗记录']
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
    const hasCaption = (production && comparisonText.value)
      || (detail && props.display && ['C_confirmation', 'production', 'quality'].includes(finding.candidate_id))
    if (title && !hasCaption && !report.headline.includes(title) && title !== card.label && title !== detail) {
      card.lines.push(title)
    }
    if (detail && detail !== report.headline && !card.lines.includes(detail)) card.lines.push(detail)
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

const validDaily = computed(() => [...props.dailyRecords]
  .filter((row): row is LeadershipPeriodRecord & { cut_length_m: number } => row.cut_length_m != null && Number.isFinite(row.cut_length_m))
  .sort((a, b) => a.period_start.localeCompare(b.period_start)))

const fmtLen = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

const inclusivePeriodDays = computed(() => {
  const s = scope.value?.period_start
  const e = scope.value?.period_end
  if (!s || !e) return validDaily.value.length
  const ms = Date.parse(`${e}T00:00:00Z`) - Date.parse(`${s}T00:00:00Z`)
  if (!Number.isFinite(ms) || ms < 0) return validDaily.value.length
  return Math.round(ms / 86_400_000) + 1
})

const derivedMetrics = computed(() => {
  if (!validDaily.value.length) return null
  const totalCut = props.appliedTotal?.cut_length_m ?? validDaily.value.reduce((sum, r) => sum + r.cut_length_m, 0)
  const totalGroove = props.appliedTotal?.groove_length_m ?? null
  const totalSec = props.appliedTotal?.work_time_seconds ?? null
  const hours = totalSec != null && totalSec > 0 ? totalSec / 3600 : null
  const unitRate = hours != null && totalCut > 0 ? totalCut / hours : null
  const grooveShare = totalGroove != null && totalCut > 0 ? (totalGroove / totalCut) * 100 : null
  const avgDaily = inclusivePeriodDays.value > 0 ? totalCut / inclusivePeriodDays.value : null
  const peak = validDaily.value.reduce((best, r) => (r.cut_length_m > best.cut_length_m ? r : best), validDaily.value[0])
  const peakMultiple = avgDaily != null && avgDaily > 0 ? peak.cut_length_m / avgDaily : null
  return {
    totalCut,
    hours,
    unitRate,
    grooveShare,
    avgDaily,
    peak,
    peakMultiple,
  }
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

const traceChart = computed(() => {
  const list = validDaily.value
  const stats = derivedMetrics.value
  if (list.length < 2 || !stats) return null
  const W = svgWidth.value
  const H = 92
  const pL = 10
  const pR = 10
  const pT = 22
  const pB = 18
  const pw = W - pL - pR
  const ph = H - pT - pB
  const base = pT + ph
  const maxV = Math.max(...list.map(r => r.cut_length_m), stats.avgDaily ?? 0, 1)
  const minV = Math.min(...list.map(r => r.cut_length_m)) * 0.72
  const span = Math.max(maxV - minV, 1)
  const pts = list.map((row, i) => ({
    x: pL + (i / (list.length - 1)) * pw,
    y: base - ((row.cut_length_m - minV) / span) * ph,
    row,
  }))
  const peakIdx = list.reduce((best, r, i) => (r.cut_length_m > list[best].cut_length_m ? i : best), 0)
  const peak = pts[peakIdx]
  const avgY = stats.avgDaily != null ? base - ((stats.avgDaily - minV) / span) * ph : null
  const lineD = smoothPath(pts)
  const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${base} L${pts[0].x.toFixed(1)},${base} Z`
  const half = pw / Math.max(pts.length - 1, 1) / 2
  const hits = pts.map((p, i) => ({
    i,
    x: Math.max(0, p.x - half),
    w: half * 2,
    cx: p.x,
  }))
  return { W, H, pL, pR, pT, base, pts, peak, avgY, lineD, areaD, hits }
})

const activePoint = computed(() => {
  if (hoveredIndex.value == null || !traceChart.value) return null
  return traceChart.value.pts[hoveredIndex.value] ?? null
})

const validWorkshopTrend = computed(() => [...props.workshopTrend]
  .filter(row => Number.isFinite(row.confirmation_rate))
  .sort((a, b) => a.report_date.localeCompare(b.report_date)))

const isWorkshopMode = computed(() => !validDaily.value.length && Boolean(props.workshopReport || validWorkshopTrend.value.length))

const workshopStats = computed(() => {
  if (!isWorkshopMode.value || !props.workshopReport) return null
  const rep = props.workshopReport
  const days = Math.max(inclusivePeriodDays.value, validWorkshopTrend.value.length, 1)
  const avgTasks = rep.item_count / days
  const pendingShare = rep.item_count > 0 ? (rep.pending_count / rep.item_count) * 100 : null
  const peak = validWorkshopTrend.value.length
    ? validWorkshopTrend.value.reduce((best, r) => (r.task_count > best.task_count ? r : best), validWorkshopTrend.value[0])
    : null
  const peakMultiple = peak && avgTasks > 0 ? peak.task_count / avgTasks : null
  const avgRate = rep.confirmation_rate ?? (rep.item_count > 0 ? (rep.confirmed_count / rep.item_count) * 100 : null)
  return { rep, days, avgTasks, pendingShare, peak, peakMultiple, avgRate }
})

const workshopTraceChart = computed(() => {
  const list = validWorkshopTrend.value
  const stats = workshopStats.value
  if (list.length < 2 || !stats) return null
  const W = svgWidth.value
  const H = 92
  const pL = 10
  const pR = 10
  const pT = 22
  const pB = 18
  const pw = W - pL - pR
  const ph = H - pT - pB
  const base = pT + ph
  const vals = list.map(r => r.confirmation_rate)
  const maxV = Math.max(...vals, stats.avgRate ?? 0, 100)
  const minV = Math.max(0, Math.min(...vals, stats.avgRate ?? 100) - 12)
  const span = Math.max(maxV - minV, 1)
  const pts = list.map((row, i) => ({
    x: pL + (i / (list.length - 1)) * pw,
    y: base - ((row.confirmation_rate - minV) / span) * ph,
    row,
  }))
  const peakIdx = list.reduce((best, r, i) => (r.confirmation_rate > list[best].confirmation_rate ? i : best), 0)
  const peak = pts[peakIdx]
  const avgY = stats.avgRate != null ? base - ((stats.avgRate - minV) / span) * ph : null
  const lineD = smoothPath(pts)
  const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${base} L${pts[0].x.toFixed(1)},${base} Z`
  const half = pw / Math.max(pts.length - 1, 1) / 2
  const hits = pts.map((p, i) => ({ i, x: Math.max(0, p.x - half), w: half * 2 }))
  return { W, H, pL, pR, pT, base, pts, peak, avgY, lineD, areaD, hits }
})

const activeWorkshopPoint = computed(() => {
  if (hoveredIndex.value == null || !workshopTraceChart.value) return null
  return workshopTraceChart.value.pts[hoveredIndex.value] ?? null
})

const validWeldingDaily = computed(() => [...(props.weldingReport?.daily ?? [])]
  .filter(row => Number.isFinite(row.weld_length_m))
  .sort((a, b) => a.production_date.localeCompare(b.production_date)))

const isWeldingMode = computed(() => !validDaily.value.length && !isWorkshopMode.value && Boolean(props.weldingReport && validWeldingDaily.value.length))

const weldingStats = computed(() => {
  if (!isWeldingMode.value || !props.weldingReport) return null
  const summary = props.weldingReport.summary
  const totalLen = summary.weld_length_m
  const hours = summary.working_hours > 0 ? summary.working_hours : null
  const unitRate = summary.output_per_hour ?? (hours != null && totalLen > 0 ? totalLen / hours : null)
  const wrapLen = summary.wrap_length_m
  const wrapShare = totalLen > 0 ? (wrapLen / totalLen) * 100 : null
  const days = Math.max(inclusivePeriodDays.value, validWeldingDaily.value.length, 1)
  const avgDaily = totalLen / days
  const peak = validWeldingDaily.value.reduce((best, r) => (r.weld_length_m > best.weld_length_m ? r : best), validWeldingDaily.value[0])
  const peakMultiple = avgDaily > 0 ? peak.weld_length_m / avgDaily : null
  return { totalLen, hours, unitRate, wrapShare, avgDaily, peak, peakMultiple }
})

const weldingTraceChart = computed(() => {
  const list = validWeldingDaily.value
  const stats = weldingStats.value
  if (list.length < 2 || !stats) return null
  const W = svgWidth.value
  const H = 92
  const pL = 10
  const pR = 10
  const pT = 22
  const pB = 18
  const pw = W - pL - pR
  const ph = H - pT - pB
  const base = pT + ph
  const maxV = Math.max(...list.map(r => r.weld_length_m), stats.avgDaily, 1)
  const minV = Math.min(...list.map(r => r.weld_length_m)) * 0.72
  const span = Math.max(maxV - minV, 1)
  const pts = list.map((row, i) => ({
    x: pL + (i / (list.length - 1)) * pw,
    y: base - ((row.weld_length_m - minV) / span) * ph,
    row,
  }))
  const peakIdx = list.reduce((best, r, i) => (r.weld_length_m > list[best].weld_length_m ? i : best), 0)
  const peak = pts[peakIdx]
  const avgY = base - ((stats.avgDaily - minV) / span) * ph
  const lineD = smoothPath(pts)
  const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${base} L${pts[0].x.toFixed(1)},${base} Z`
  const half = pw / Math.max(pts.length - 1, 1) / 2
  const hits = pts.map((p, i) => ({ i, x: Math.max(0, p.x - half), w: half * 2 }))
  return { W, H, pL, pR, pT, base, pts, peak, avgY, lineD, areaD, hits }
})

const activeWeldingPoint = computed(() => {
  if (hoveredIndex.value == null || !weldingTraceChart.value) return null
  return weldingTraceChart.value.pts[hoveredIndex.value] ?? null
})

const validProfileTrend = computed(() => [...(props.profileReport?.trend ?? [])]
  .filter(row => row.activity.utilization != null && Number.isFinite(row.activity.utilization))
  .sort((a, b) => a.period.localeCompare(b.period)))

const isProfileMode = computed(() => !validDaily.value.length && !isWorkshopMode.value && !isWeldingMode.value
  && Boolean(props.profileReport && (validProfileTrend.value.length || props.profileReport.summary.activity.utilization !== null)))

const profileStats = computed(() => {
  if (!isProfileMode.value || !props.profileReport) return null
  const rep = props.profileReport
  const hourly = rep.granularity === 'hour'
  const fmtBucket = (p: string) => hourly ? p.slice(11, 16) : p.slice(5, 10)
  const avgUtil = validProfileTrend.value.length
    ? validProfileTrend.value.reduce((s, r) => s + (r.activity.utilization ?? 0), 0) / validProfileTrend.value.length
    : rep.summary.activity.utilization
  const peak = rep.trend.length
    ? rep.trend.reduce((best, r) => (r.activity.completed_parts > best.activity.completed_parts ? r : best), rep.trend[0])
    : null
  return {
    hourly,
    fmtBucket,
    util: rep.summary.activity.utilization,
    cov: rep.summary.activity.coverage,
    avgUtil,
    peak,
  }
})

const profileTraceChart = computed(() => {
  const list = validProfileTrend.value
  const stats = profileStats.value
  if (list.length < 2 || !stats) return null
  const W = svgWidth.value
  const H = 92
  const pL = 10
  const pR = 10
  const pT = 22
  const pB = 18
  const pw = W - pL - pR
  const ph = H - pT - pB
  const base = pT + ph
  const vals = list.map(r => r.activity.utilization ?? 0)
  const avg = stats.avgUtil ?? vals[0]
  const maxV = Math.max(...vals, avg, 100)
  const minV = Math.max(0, Math.min(...vals, avg) - 12)
  const span = Math.max(maxV - minV, 1)
  const pts = list.map((row, i) => ({
    x: pL + (i / (list.length - 1)) * pw,
    y: base - (((row.activity.utilization ?? 0) - minV) / span) * ph,
    row,
  }))
  const peakIdx = list.reduce((best, r, i) => ((r.activity.utilization ?? 0) > (list[best].activity.utilization ?? 0) ? i : best), 0)
  const peak = pts[peakIdx]
  const avgY = base - ((avg - minV) / span) * ph
  const lineD = smoothPath(pts)
  const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${base} L${pts[0].x.toFixed(1)},${base} Z`
  const half = pw / Math.max(pts.length - 1, 1) / 2
  const hits = pts.map((p, i) => ({ i, x: Math.max(0, p.x - half), w: half * 2 }))
  return { W, H, pL, pR, pT, base, pts, peak, avg, avgY, lineD, areaD, hits }
})

const activeProfilePoint = computed(() => {
  if (hoveredIndex.value == null || !profileTraceChart.value) return null
  return profileTraceChart.value.pts[hoveredIndex.value] ?? null
})

const evidenceCountText = computed(() => {
  const parts: string[] = []
  if (isProfileMode.value && props.profileReport) {
    parts.push(`${props.profileReport.summary.lot_count} 份原料`)
    if (validProfileTrend.value.length) parts.push(`${validProfileTrend.value.length} 个有效时段`)
  } else if (isWeldingMode.value && props.weldingReport) {
    parts.push(`${props.weldingReport.summary.job_count} 条作业`)
    if (validWeldingDaily.value.length) parts.push(`${validWeldingDaily.value.length} 个有效日`)
  } else if (isWorkshopMode.value && props.workshopReport) {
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

      <div v-if="derivedMetrics && (traceChart || derivedMetrics.unitRate != null || derivedMetrics.grooveShare != null)" class="cb-trace-box">
        <template v-if="traceChart">
          <div class="cb-trace-head">
            <span class="cb-trace-title"><i aria-hidden="true" />区间切割长度与均值参考（米）</span>
            <span class="cb-trace-readout">
              <template v-if="activePoint">
                {{ activePoint.row.period_start.slice(5, 7) }}月{{ activePoint.row.period_start.slice(8, 10) }}日 · 切割
                <strong>{{ fmtLen.format(activePoint.row.cut_length_m) }}</strong> m
                <template v-if="activePoint.row.groove_length_m != null">
                  · 坡口 <strong>{{ fmtLen.format(activePoint.row.groove_length_m) }}</strong> m
                </template>
              </template>
              <template v-else>
                峰值 <em>{{ traceChart.peak.row.period_start.slice(5, 7) }}月{{ traceChart.peak.row.period_start.slice(8, 10) }}日</em> ·
                <strong>{{ fmtLen.format(traceChart.peak.row.cut_length_m) }}</strong> m
                <template v-if="derivedMetrics.avgDaily != null">
                  （日均 {{ fmtLen.format(derivedMetrics.avgDaily) }} m）
                </template>
              </template>
            </span>
          </div>
          <svg
            ref="svgEl"
            class="cb-trace-svg"
            :viewBox="`0 0 ${traceChart.W} ${traceChart.H}`"
            aria-label="区间切割长度均值与峰值参考图"
            @mouseleave="hoveredIndex = null"
          >
            <defs>
              <linearGradient :id="traceGradId" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" class="cb-area-stop-top" />
                <stop offset="100%" class="cb-area-stop-bot" />
              </linearGradient>
            </defs>
            <line
              v-if="traceChart.avgY != null"
              :x1="traceChart.pL"
              :y1="traceChart.avgY"
              :x2="traceChart.W - traceChart.pR"
              :y2="traceChart.avgY"
              class="cb-avg-line"
              stroke-dasharray="3 4"
            />
            <path :d="traceChart.areaD" :fill="`url(#${traceGradId})`" />
            <path :d="traceChart.lineD" fill="none" class="cb-trace-line" stroke-width="2" stroke-linecap="round" />
            <text v-if="traceChart.avgY != null && derivedMetrics.avgDaily != null" :x="traceChart.pL" :y="traceChart.avgY - 5" class="cb-svg-muted cb-avg-label">
              日均 {{ fmtLen.format(derivedMetrics.avgDaily) }}
            </text>
            <line
              v-if="activePoint"
              :x1="activePoint.x"
              :y1="traceChart.pT"
              :x2="activePoint.x"
              :y2="traceChart.base"
              class="cb-cursor-line"
              stroke-dasharray="2 3"
            />
            <line
              :x1="traceChart.peak.x"
              :y1="traceChart.peak.y"
              :x2="traceChart.peak.x"
              :y2="traceChart.base"
              class="cb-peak-stem"
              stroke-dasharray="2 3"
            />
            <circle :cx="traceChart.peak.x" :cy="traceChart.peak.y" r="4" class="cb-peak-dot" stroke-width="2" />
            <text :x="traceChart.peak.x" :y="traceChart.peak.y - 9" text-anchor="middle" class="cb-peak-label">
              {{ traceChart.peak.row.period_start.slice(5) }}
            </text>
            <text :x="traceChart.pts[0].x" :y="traceChart.H - 2" text-anchor="start" class="cb-svg-muted">
              {{ traceChart.pts[0].row.period_start.slice(5) }}
            </text>
            <text :x="traceChart.pts[traceChart.pts.length - 1].x" :y="traceChart.H - 2" text-anchor="end" class="cb-svg-muted">
              {{ traceChart.pts[traceChart.pts.length - 1].row.period_start.slice(5) }}
            </text>
            <rect
              v-for="hit in traceChart.hits"
              :key="hit.i"
              :x="hit.x"
              y="0"
              :width="hit.w"
              :height="traceChart.H"
              fill="transparent"
              @mouseenter="hoveredIndex = hit.i"
            />
          </svg>
        </template>

        <div class="cb-metrics" aria-label="关键衍生指标">
          <div v-if="derivedMetrics.unitRate != null" class="cb-tm">
            <div class="cb-tm-lbl">单位工时产出</div>
            <div class="cb-tm-val">{{ fmtLen.format(derivedMetrics.unitRate) }}<small>m/h</small></div>
            <div v-if="derivedMetrics.hours != null" class="cb-tm-sub">
              {{ fmtLen.format(derivedMetrics.totalCut) }} m ÷ {{ fmtLen.format(derivedMetrics.hours) }} h
            </div>
          </div>
          <div v-if="derivedMetrics.grooveShare != null" class="cb-tm">
            <div class="cb-tm-lbl">坡口长度占比</div>
            <div class="cb-tm-val">{{ derivedMetrics.grooveShare.toFixed(1) }}<small>%</small></div>
            <div class="cb-tm-bar"><i :style="{ width: `${Math.min(100, derivedMetrics.grooveShare)}%` }" /></div>
          </div>
          <div class="cb-tm">
            <div class="cb-tm-lbl">
              <span>单日产量峰值</span>
              <span>{{ derivedMetrics.peak.period_start.slice(5, 7) }}月{{ derivedMetrics.peak.period_start.slice(8, 10) }}日</span>
            </div>
            <div class="cb-tm-val">{{ fmtLen.format(derivedMetrics.peak.cut_length_m) }}<small>米</small></div>
            <div v-if="derivedMetrics.avgDaily != null && derivedMetrics.peakMultiple != null" class="cb-tm-sub">
              为日均 {{ fmtLen.format(derivedMetrics.avgDaily) }} 米的 {{ derivedMetrics.peakMultiple.toFixed(1) }}×
            </div>
          </div>
        </div>
      </div>

      <div v-else-if="workshopStats && (workshopTraceChart || workshopStats.pendingShare != null)" class="cb-trace-box">
        <template v-if="workshopTraceChart">
          <div class="cb-trace-head">
            <span class="cb-trace-title"><i aria-hidden="true" />区间任务确认率与均值参考（%）</span>
            <span class="cb-trace-readout">
              <template v-if="activeWorkshopPoint">
                {{ activeWorkshopPoint.row.report_date.slice(5, 7) }}月{{ activeWorkshopPoint.row.report_date.slice(8, 10) }}日 · 确认率
                <strong>{{ (activeWorkshopPoint.row.confirmation_rate ?? 0).toFixed(1) }}</strong>% · 已确认
                <strong>{{ activeWorkshopPoint.row.confirmed_count }}/{{ activeWorkshopPoint.row.task_count }}</strong> 项
              </template>
              <template v-else>
                峰值 <em>{{ workshopTraceChart.peak.row.report_date.slice(5, 7) }}月{{ workshopTraceChart.peak.row.report_date.slice(8, 10) }}日</em> ·
                <strong>{{ (workshopTraceChart.peak.row.confirmation_rate ?? 0).toFixed(1) }}</strong>%
                <template v-if="workshopStats.avgRate != null">
                  （均值 {{ workshopStats.avgRate.toFixed(1) }}%）
                </template>
              </template>
            </span>
          </div>
          <svg
            ref="svgEl"
            class="cb-trace-svg"
            :viewBox="`0 0 ${workshopTraceChart.W} ${workshopTraceChart.H}`"
            aria-label="区间任务确认率均值与峰值参考图"
            @mouseleave="hoveredIndex = null"
          >
            <defs>
              <linearGradient :id="traceGradId" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" class="cb-area-stop-top" />
                <stop offset="100%" class="cb-area-stop-bot" />
              </linearGradient>
            </defs>
            <line
              v-if="workshopTraceChart.avgY != null"
              :x1="workshopTraceChart.pL"
              :y1="workshopTraceChart.avgY"
              :x2="workshopTraceChart.W - workshopTraceChart.pR"
              :y2="workshopTraceChart.avgY"
              class="cb-avg-line"
              stroke-dasharray="3 4"
            />
            <path :d="workshopTraceChart.areaD" :fill="`url(#${traceGradId})`" />
            <path :d="workshopTraceChart.lineD" fill="none" class="cb-trace-line" stroke-width="2" stroke-linecap="round" />
            <text v-if="workshopTraceChart.avgY != null && workshopStats.avgRate != null" :x="workshopTraceChart.pL" :y="workshopTraceChart.avgY - 5" class="cb-svg-muted cb-avg-label">
              均值 {{ workshopStats.avgRate.toFixed(1) }}%
            </text>
            <line
              v-if="activeWorkshopPoint"
              :x1="activeWorkshopPoint.x"
              :y1="workshopTraceChart.pT"
              :x2="activeWorkshopPoint.x"
              :y2="workshopTraceChart.base"
              class="cb-cursor-line"
              stroke-dasharray="2 3"
            />
            <line
              :x1="workshopTraceChart.peak.x"
              :y1="workshopTraceChart.peak.y"
              :x2="workshopTraceChart.peak.x"
              :y2="workshopTraceChart.base"
              class="cb-peak-stem"
              stroke-dasharray="2 3"
            />
            <circle :cx="workshopTraceChart.peak.x" :cy="workshopTraceChart.peak.y" r="4" class="cb-peak-dot" stroke-width="2" />
            <text :x="workshopTraceChart.peak.x" :y="workshopTraceChart.peak.y - 9" text-anchor="middle" class="cb-peak-label">
              {{ workshopTraceChart.peak.row.report_date.slice(5) }}
            </text>
            <text :x="workshopTraceChart.pts[0].x" :y="workshopTraceChart.H - 2" text-anchor="start" class="cb-svg-muted">
              {{ workshopTraceChart.pts[0].row.report_date.slice(5) }}
            </text>
            <text :x="workshopTraceChart.pts[workshopTraceChart.pts.length - 1].x" :y="workshopTraceChart.H - 2" text-anchor="end" class="cb-svg-muted">
              {{ workshopTraceChart.pts[workshopTraceChart.pts.length - 1].row.report_date.slice(5) }}
            </text>
            <rect
              v-for="hit in workshopTraceChart.hits"
              :key="hit.i"
              :x="hit.x"
              y="0"
              :width="hit.w"
              :height="workshopTraceChart.H"
              fill="transparent"
              @mouseenter="hoveredIndex = hit.i"
            />
          </svg>
        </template>

        <div class="cb-metrics" aria-label="关键衍生指标">
          <div class="cb-tm">
            <div class="cb-tm-lbl">日均任务数</div>
            <div class="cb-tm-val">{{ fmtLen.format(workshopStats.avgTasks) }}<small>项/日</small></div>
            <div class="cb-tm-sub">{{ workshopStats.rep.item_count }} 项 ÷ {{ workshopStats.days }} 天</div>
          </div>
          <div v-if="workshopStats.pendingShare != null" class="cb-tm">
            <div class="cb-tm-lbl">待确认占比</div>
            <div class="cb-tm-val">{{ workshopStats.pendingShare.toFixed(1) }}<small>%</small></div>
            <div class="cb-tm-bar"><i :style="{ width: `${Math.min(100, workshopStats.pendingShare)}%` }" /></div>
          </div>
          <div v-if="workshopStats.peak" class="cb-tm">
            <div class="cb-tm-lbl">
              <span>单日任务峰值</span>
              <span>{{ workshopStats.peak.report_date.slice(5, 7) }}月{{ workshopStats.peak.report_date.slice(8, 10) }}日</span>
            </div>
            <div class="cb-tm-val">{{ workshopStats.peak.task_count }}<small>项</small></div>
            <div v-if="workshopStats.peakMultiple != null" class="cb-tm-sub">
              为日均 {{ fmtLen.format(workshopStats.avgTasks) }} 项的 {{ workshopStats.peakMultiple.toFixed(1) }}×
            </div>
          </div>
        </div>
      </div>

      <div v-else-if="weldingStats && (weldingTraceChart || weldingStats.unitRate != null || weldingStats.wrapShare != null)" class="cb-trace-box">
        <template v-if="weldingTraceChart">
          <div class="cb-trace-head">
            <span class="cb-trace-title"><i aria-hidden="true" />区间焊接长度与均值参考（米）</span>
            <span class="cb-trace-readout">
              <template v-if="activeWeldingPoint">
                {{ activeWeldingPoint.row.production_date.slice(5, 7) }}月{{ activeWeldingPoint.row.production_date.slice(8, 10) }}日 · 焊接
                <strong>{{ fmtLen.format(activeWeldingPoint.row.weld_length_m) }}</strong> m ·
                <strong>{{ activeWeldingPoint.row.involved_part_count }}</strong> 件
              </template>
              <template v-else>
                峰值 <em>{{ weldingTraceChart.peak.row.production_date.slice(5, 7) }}月{{ weldingTraceChart.peak.row.production_date.slice(8, 10) }}日</em> ·
                <strong>{{ fmtLen.format(weldingTraceChart.peak.row.weld_length_m) }}</strong> m
                （日均 {{ fmtLen.format(weldingStats.avgDaily) }} m）
              </template>
            </span>
          </div>
          <svg
            ref="svgEl"
            class="cb-trace-svg"
            :viewBox="`0 0 ${weldingTraceChart.W} ${weldingTraceChart.H}`"
            aria-label="区间焊接长度均值与峰值参考图"
            @mouseleave="hoveredIndex = null"
          >
            <defs>
              <linearGradient :id="traceGradId" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" class="cb-area-stop-top" />
                <stop offset="100%" class="cb-area-stop-bot" />
              </linearGradient>
            </defs>
            <line :x1="weldingTraceChart.pL" :y1="weldingTraceChart.avgY" :x2="weldingTraceChart.W - weldingTraceChart.pR" :y2="weldingTraceChart.avgY" class="cb-avg-line" stroke-dasharray="3 4" />
            <path :d="weldingTraceChart.areaD" :fill="`url(#${traceGradId})`" />
            <path :d="weldingTraceChart.lineD" fill="none" class="cb-trace-line" stroke-width="2" stroke-linecap="round" />
            <text :x="weldingTraceChart.pL" :y="weldingTraceChart.avgY - 5" class="cb-svg-muted cb-avg-label">
              日均 {{ fmtLen.format(weldingStats.avgDaily) }}
            </text>
            <line v-if="activeWeldingPoint" :x1="activeWeldingPoint.x" :y1="weldingTraceChart.pT" :x2="activeWeldingPoint.x" :y2="weldingTraceChart.base" class="cb-cursor-line" stroke-dasharray="2 3" />
            <line :x1="weldingTraceChart.peak.x" :y1="weldingTraceChart.peak.y" :x2="weldingTraceChart.peak.x" :y2="weldingTraceChart.base" class="cb-peak-stem" stroke-dasharray="2 3" />
            <circle :cx="weldingTraceChart.peak.x" :cy="weldingTraceChart.peak.y" r="4" class="cb-peak-dot" stroke-width="2" />
            <text :x="weldingTraceChart.peak.x" :y="weldingTraceChart.peak.y - 9" text-anchor="middle" class="cb-peak-label">
              {{ weldingTraceChart.peak.row.production_date.slice(5) }}
            </text>
            <text :x="weldingTraceChart.pts[0].x" :y="weldingTraceChart.H - 2" text-anchor="start" class="cb-svg-muted">
              {{ weldingTraceChart.pts[0].row.production_date.slice(5) }}
            </text>
            <text :x="weldingTraceChart.pts[weldingTraceChart.pts.length - 1].x" :y="weldingTraceChart.H - 2" text-anchor="end" class="cb-svg-muted">
              {{ weldingTraceChart.pts[weldingTraceChart.pts.length - 1].row.production_date.slice(5) }}
            </text>
            <rect v-for="hit in weldingTraceChart.hits" :key="hit.i" :x="hit.x" y="0" :width="hit.w" :height="weldingTraceChart.H" fill="transparent" @mouseenter="hoveredIndex = hit.i" />
          </svg>
        </template>

        <div class="cb-metrics" aria-label="关键衍生指标">
          <div v-if="weldingStats.unitRate != null" class="cb-tm">
            <div class="cb-tm-lbl">单位工时产出</div>
            <div class="cb-tm-val">{{ fmtLen.format(weldingStats.unitRate) }}<small>m/h</small></div>
            <div v-if="weldingStats.hours != null" class="cb-tm-sub">
              {{ fmtLen.format(weldingStats.totalLen) }} m ÷ {{ fmtLen.format(weldingStats.hours) }} h
            </div>
          </div>
          <div v-if="weldingStats.wrapShare != null" class="cb-tm">
            <div class="cb-tm-lbl">包角焊占比</div>
            <div class="cb-tm-val">{{ weldingStats.wrapShare.toFixed(1) }}<small>%</small></div>
            <div class="cb-tm-bar"><i :style="{ width: `${Math.min(100, weldingStats.wrapShare)}%` }" /></div>
          </div>
          <div class="cb-tm">
            <div class="cb-tm-lbl">
              <span>单日产量峰值</span>
              <span>{{ weldingStats.peak.production_date.slice(5, 7) }}月{{ weldingStats.peak.production_date.slice(8, 10) }}日</span>
            </div>
            <div class="cb-tm-val">{{ fmtLen.format(weldingStats.peak.weld_length_m) }}<small>米</small></div>
            <div v-if="weldingStats.peakMultiple != null" class="cb-tm-sub">
              为日均 {{ fmtLen.format(weldingStats.avgDaily) }} 米的 {{ weldingStats.peakMultiple.toFixed(1) }}×
            </div>
          </div>
        </div>
      </div>

      <div v-else-if="profileStats && (profileTraceChart || profileStats.util != null || profileStats.cov != null)" class="cb-trace-box">
        <template v-if="profileTraceChart">
          <div class="cb-trace-head">
            <span class="cb-trace-title"><i aria-hidden="true" />{{ profileStats.hourly ? '分时段' : '分日' }}采集稼动率与均值参考（%）</span>
            <span class="cb-trace-readout">
              <template v-if="activeProfilePoint">
                {{ profileStats.fmtBucket(activeProfilePoint.row.period) }} · 稼动率
                <strong>{{ (activeProfilePoint.row.activity.utilization ?? 0).toFixed(1) }}%</strong> · 完工
                <strong>{{ activeProfilePoint.row.activity.completed_parts }}</strong> 件
              </template>
              <template v-else>
                峰值 <em>{{ profileStats.fmtBucket(profileTraceChart.peak.row.period) }}</em> ·
                <strong>{{ (profileTraceChart.peak.row.activity.utilization ?? 0).toFixed(1) }}%</strong>
                （均值 {{ profileTraceChart.avg.toFixed(1) }}%）
              </template>
            </span>
          </div>
          <svg
            ref="svgEl"
            class="cb-trace-svg"
            :viewBox="`0 0 ${profileTraceChart.W} ${profileTraceChart.H}`"
            aria-label="型材切割采集稼动率均值与峰值参考图"
            @mouseleave="hoveredIndex = null"
          >
            <defs>
              <linearGradient :id="traceGradId" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" class="cb-area-stop-top" />
                <stop offset="100%" class="cb-area-stop-bot" />
              </linearGradient>
            </defs>
            <line :x1="profileTraceChart.pL" :y1="profileTraceChart.avgY" :x2="profileTraceChart.W - profileTraceChart.pR" :y2="profileTraceChart.avgY" class="cb-avg-line" stroke-dasharray="3 4" />
            <path :d="profileTraceChart.areaD" :fill="`url(#${traceGradId})`" />
            <path :d="profileTraceChart.lineD" fill="none" class="cb-trace-line" stroke-width="2" stroke-linecap="round" />
            <text :x="profileTraceChart.pL" :y="profileTraceChart.avgY - 5" class="cb-svg-muted cb-avg-label">
              均值 {{ profileTraceChart.avg.toFixed(1) }}%
            </text>
            <line v-if="activeProfilePoint" :x1="activeProfilePoint.x" :y1="profileTraceChart.pT" :x2="activeProfilePoint.x" :y2="profileTraceChart.base" class="cb-cursor-line" stroke-dasharray="2 3" />
            <line :x1="profileTraceChart.peak.x" :y1="profileTraceChart.peak.y" :x2="profileTraceChart.peak.x" :y2="profileTraceChart.base" class="cb-peak-stem" stroke-dasharray="2 3" />
            <circle :cx="profileTraceChart.peak.x" :cy="profileTraceChart.peak.y" r="4" class="cb-peak-dot" stroke-width="2" />
            <text :x="profileTraceChart.peak.x" :y="profileTraceChart.peak.y - 9" text-anchor="middle" class="cb-peak-label">
              {{ profileStats.fmtBucket(profileTraceChart.peak.row.period) }}
            </text>
            <text :x="profileTraceChart.pts[0].x" :y="profileTraceChart.H - 2" text-anchor="start" class="cb-svg-muted">
              {{ profileStats.fmtBucket(profileTraceChart.pts[0].row.period) }}
            </text>
            <text :x="profileTraceChart.pts[profileTraceChart.pts.length - 1].x" :y="profileTraceChart.H - 2" text-anchor="end" class="cb-svg-muted">
              {{ profileStats.fmtBucket(profileTraceChart.pts[profileTraceChart.pts.length - 1].row.period) }}
            </text>
            <rect v-for="hit in profileTraceChart.hits" :key="hit.i" :x="hit.x" y="0" :width="hit.w" :height="profileTraceChart.H" fill="transparent" @mouseenter="hoveredIndex = hit.i" />
          </svg>
        </template>

        <div class="cb-metrics" aria-label="关键衍生指标">
          <div v-if="profileStats.util != null" class="cb-tm">
            <div class="cb-tm-lbl">采集时段稼动率</div>
            <div class="cb-tm-val">{{ profileStats.util.toFixed(1) }}<small>%</small></div>
            <div class="cb-tm-bar is-teal"><i :style="{ width: `${Math.min(100, profileStats.util)}%` }" /></div>
          </div>
          <div v-if="profileStats.cov != null" class="cb-tm">
            <div class="cb-tm-lbl">日历覆盖率</div>
            <div class="cb-tm-val">{{ profileStats.cov.toFixed(1) }}<small>%</small></div>
            <div class="cb-tm-bar"><i :style="{ width: `${Math.min(100, profileStats.cov)}%` }" /></div>
          </div>
          <div v-if="profileStats.peak" class="cb-tm">
            <div class="cb-tm-lbl">
              <span>{{ profileStats.hourly ? '单时段峰值' : '单日峰值' }}</span>
              <span>{{ profileStats.fmtBucket(profileStats.peak.period) }}</span>
            </div>
            <div class="cb-tm-val">{{ profileStats.peak.activity.completed_parts }}<small>件</small></div>
            <div class="cb-tm-sub">
              {{ profileStats.peak.lot_count }} 份原料<template v-if="profileStats.peak.cut_length_m != null"> · {{ fmtLen.format(profileStats.peak.cut_length_m) }} 米</template>
            </div>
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
.cb-lead h3 { margin: 0; font-size: 18px; font-weight: 650; line-height: 1.5; letter-spacing: -0.015em; color: var(--cb-fg); }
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
.cb-tm-val { display: flex; align-items: baseline; gap: 5px; font-size: 20px; font-weight: 660; letter-spacing: -0.02em; color: var(--cb-fg); line-height: 1.15; white-space: nowrap; }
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
