<script setup lang="ts">
import { comparisonChange } from '@/utils/comparisonMetrics'
import type { AnalysisBrief, AnalysisDisplay } from '@/api/generated/types.gen'
import { computed } from 'vue'
import AppIcon from '@/components/common/AppIcon.vue'
import { stripAnalysisFactIds } from '@/utils/analysisReferences.ts'

const props = defineProps<{
  brief?: AnalysisBrief | null
  display?: AnalysisDisplay | null
}>()
const content = computed(() => props.display ?? props.brief)
const scope = computed(() => content.value?.scope)
const briefPeriod = computed(() => {
  const window = props.display?.scope
  if (window?.window_start && window.window_end) {
    return [window.window_start, window.window_end].map(time => time.slice(0, 16).replace('T', ' ')).join(' 至 ')
  }
  if (!scope.value) return ''
  const { period_start, period_end } = scope.value
  return period_start === period_end ? period_start : `${period_start} 至 ${period_end}`
})
const periodNotice = computed(() => props.display?.scope.ongoing || props.display?.notices.includes('周期未结束')
  || (!props.display && props.brief?.data_quality.some(item => item.includes('当前统计周期尚未结束'))))

const categories = computed(() => {
  switch (props.display?.profile_id ?? scope.value?.report_type) {
    case 'cutting_workshop':
    case 'workshop': return ['本期任务量与周期对比', '确认状态']
    case 'cutting_leadership':
    case 'leadership': return ['生产规模与周期对比', '生产分布']
    case 'cutting_energy': return ['本期任务量与周期对比', '能耗记录']
    case 'welding': return ['焊接生产特点', '作业记录']
    case 'profile_cutting': return ['套料与完工情况', '设备运行与异常']
    default: return ['本期任务量与周期对比', '切割作业情况']
  }
})

const periodText = computed(() => {
  if (periodNotice.value) return '当前统计周期尚未结束，与上一完整周期的对比仅供参考，不代表最终产出变化。'
  const { comparison_start: start, comparison_end: end } = scope.value ?? {}
  if (start && end) return `本期与 ${start === end ? start : start + ' 至 ' + end} 的生产记录对比。`
  return '本期没有可比周期，仅分析所选时段内的生产记录。'
})

const comparisonText = computed(() => {
  const display = props.display
  if (!display) return ''
  if (display.production_comparison) return display.production_comparison
  // Older snapshots only retained some of the changes. Never infer a baseline from a rounded rate.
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

const columns = computed(() => {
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
    return cards.map((card, index) => ({ ...card, icon: ['activity', 'tasks', 'calendar'][index] }))
  }
  const [first, second] = categories.value
  const primary = { label: first, icon: 'activity', lines: [] as string[], warning: false }
  const focus = { label: second, icon: 'tasks', lines: [] as string[], warning: false }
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
  return [primary, focus, { label: '周期说明', icon: 'calendar', lines: [periodText.value], warning: periodNotice.value }]
})
</script>

<template>
  <div v-if="content" class="cutting-brief">
    <section class="brief-conclusion" aria-label="分析结论">
      <p class="brief-period">{{ scope?.line_name }} · {{ briefPeriod }}
        <template v-if="!columns.length || display?.schema_version === 'analysis-display-v3'">
          <span v-for="notice in display?.notices" :key="notice" class="brief-notice">{{ notice }}</span>
        </template>
      </p>
      <h3>{{ stripAnalysisFactIds(content.headline) }}</h3>
      <p v-if="content.summary && content.summary !== content.headline && (!display || !columns.length)" class="brief-summary">
        {{ stripAnalysisFactIds(content.summary) }}
      </p>
    </section>

    <section v-if="columns.length" aria-label="关键发现">
      <h3 class="brief-section-title">关键发现</h3>
      <div class="brief-findings">
        <article v-for="card in columns" :key="card.label" class="brief-finding" :class="{ 'brief-tone-warning': card.warning }">
          <header class="brief-card-heading">
            <AppIcon :name="card.icon" :size="22" tone="current" />
            <h4>{{ card.label }}</h4>
            <span v-if="card.icon === 'calendar' && periodNotice && display?.schema_version !== 'analysis-display-v3'" class="brief-status">周期未结束</span>
          </header>
          <p v-for="line in card.lines" :key="line" class="brief-card-copy">{{ line }}</p>
        </article>
      </div>
    </section>

    <section v-if="content.actions.length" aria-label="建议跟进">
      <h3 class="brief-section-title">建议跟进</h3>
      <div class="brief-followup">
        <article v-for="(action, index) in content.actions" :key="index" class="brief-action">
          <span class="brief-action-icon"><AppIcon name="check" :size="23" tone="current" /></span>
          <div>
            <h4>{{ stripAnalysisFactIds(action.title) }}</h4>
            <p v-if="action.detail !== action.title" class="brief-card-copy">{{ stripAnalysisFactIds(action.detail) }}</p>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.cutting-brief {
  --brief-icon-size:40px;
  --brief-accent: var(--analysis-accent);
  display:grid; gap:var(--space-4); padding:var(--space-3) var(--inset-compact) var(--space-4); min-width:0;
  color:var(--text-color-1); font-size:var(--font-body); overflow-wrap:anywhere;
}
.brief-conclusion,.brief-finding,.brief-action {
  min-width:0; border-radius:var(--report-panel-radius);
}
.brief-finding,.brief-action { background:var(--analysis-surface); }
.brief-conclusion { padding:var(--space-4); background:var(--analysis-summary-bg); }
.brief-period { margin:0 0 7px; color:var(--text-color-2); font-size:var(--font-auxiliary); }
.brief-conclusion h3,.brief-section-title { position:relative; margin:0; padding-left:var(--space-3); font-weight:600; }
.brief-conclusion h3 { font-size:var(--font-section-title); line-height:24px; }
.brief-conclusion h3::before,.brief-section-title::before {
  content:''; position:absolute; inset-block:.15em; left:0; width:var(--analysis-heading-accent); border-radius:3px; background:var(--brief-accent);
}
.brief-summary { margin:var(--space-2) 0 0; padding-left:var(--space-6); line-height:1.65; }
.brief-notice { display:inline-block; margin-left:var(--space-3); font-weight:600; color:var(--text-color-1); }
.brief-action-icon {
  display:grid; place-items:center; width:var(--brief-icon-size); height:var(--brief-icon-size);
  color:var(--brief-accent);
}
.brief-section-title { margin-bottom:var(--space-2); font-size:var(--font-section-title); }
.brief-findings,.brief-followup { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:var(--space-3); }
.brief-findings { grid-template-columns:repeat(3, minmax(0,1fr)); }
.brief-followup:has(> :only-child) { grid-template-columns:1fr; }
.brief-finding { display:flex; flex-direction:column; gap:var(--gap-compact); padding:var(--space-3) var(--inset-compact); border-top:var(--analysis-accent-width) solid var(--brief-accent); }
.brief-tone-warning { --brief-accent:var(--analysis-warning-accent); }
.brief-card-heading { display:flex; align-items:center; flex-wrap:wrap; gap:var(--gap-compact) var(--space-2); }
.brief-card-heading .app-icon { flex:none; color:var(--brief-accent); }
.brief-card-heading h4,.brief-action h4 { margin:0; color:var(--text-color-1); font-size:var(--font-emphasis); font-weight:600; }
.brief-status {
  padding:var(--space-half) 7px; border-radius:5px; background:color-mix(in srgb, var(--brief-accent) 12%, var(--analysis-surface));
  color:color-mix(in srgb, var(--brief-accent) 68%, var(--text-color-1));
  font-size:var(--font-auxiliary); font-weight:600; white-space:nowrap;
}
.brief-tone-warning .brief-status { background:var(--brief-accent); color:var(--analysis-warning-ink); }
.brief-card-copy { margin:0; color:var(--text-color-2); line-height:1.65; white-space:pre-wrap; }
.brief-action { display:flex; align-items:center; gap:var(--space-3); padding:var(--space-3) var(--inset-compact); border-left:var(--analysis-accent-width) solid var(--brief-accent); }
.brief-action-icon { flex:none; border-radius:50%; }
.brief-action > div { min-width:0; flex:1; }
.brief-action .brief-card-copy { margin-top:var(--space-1); }
@container analysis-panel (max-width:850px) {
  .brief-followup { grid-template-columns:1fr; }
}
@container analysis-panel (max-width:540px) {
  .brief-conclusion { padding:var(--space-3); }
  .brief-conclusion h3 { font-size:var(--font-section-title); }
  .brief-findings { grid-template-columns:1fr; }
}
</style>
