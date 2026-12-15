<script setup lang="ts">
import type { AnalysisResult, LeadershipReport } from '../types/reports'
import type { WeldingAnalysisReport } from '../types/welding'
import { computed } from 'vue'
import { NAlert, NButton, NCollapse, NCollapseItem } from 'naive-ui'
import AppIcon from './AppIcon.vue'
import CuttingAnalysisBrief from './CuttingAnalysisBrief.vue'
import MetricSparkline from './MetricSparkline.vue'
import { compactAnalysisFactLabel, compactAnalysisFactValue } from '../utils/analysisFactDisplay.ts'
import { formatDeviceDisplay } from '../utils/deviceDisplay.ts'
import { stripAnalysisFactIds } from '../utils/analysisReferences.ts'
import { weldingDailyKpis, weldingMetricSeries } from '../utils/weldingReport.ts'

const props = withDefaults(defineProps<{
  analysis: AnalysisResult | null
  loading: boolean
  ready: boolean
  leadershipReport?: LeadershipReport | null
  weldingReport?: WeldingAnalysisReport | null
  reportVersion?: string
  readingLatest?: boolean
  error?: string
  actionLabel?: string
  emptyMessage?: string
  showMetrics?: boolean
}>(), { readingLatest: false, error: '', actionLabel: '重新分析', emptyMessage: '报表数据加载后将自动生成分析。', showMetrics: true })
const emit = defineEmits<{ reload: []; retry: [] }>()

function formatAnalysisText(value: unknown) {
  if (props.weldingReport) return formatDeviceDisplay(value)
  return formatDeviceDisplay(value).replace(/-?\d[\d,]*\.\d{2,}/g, (raw) => {
    const numeric = Number(raw.replaceAll(',', ''))
    if (!Number.isFinite(numeric)) return raw
    return new Intl.NumberFormat('zh-CN', {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
      useGrouping: raw.includes(','),
    }).format(numeric)
  })
}

function plainAnalysisText(value: unknown) {
  return stripAnalysisFactIds(formatAnalysisText(value)).replace(/\s+/g, ' ')
}

function sectionLead(value: unknown, fallback = '数据分析结论') {
  const text = plainAnalysisText(value)
  if (!text) return fallback
  const sentence = text.split(/[。；;！!？?]/)[0].trim()
  return sentence
}

function sectionBody(value: unknown) {
  const text = plainAnalysisText(value)
  const firstBreak = text.search(/[。；;！!？?]/)
  if (firstBreak < 0 || firstBreak >= text.length - 1) return ''
  return text.slice(firstBreak + 1).trim()
}

const analysisAvailable = computed(() => props.analysis?.mode === 'model' && props.analysis.status === 'success')
const historical = computed(() => Boolean(props.analysis && (props.analysis.cache_note ||
  ((props.reportVersion || props.weldingReport?.data_version) && props.analysis.data_version !== (props.reportVersion || props.weldingReport?.data_version)))))
const conclusionTitle = computed(() => analysisAvailable.value
  ? sectionLead(props.analysis?.overview, '生产运行分析已完成') : '智能分析暂不可用')
const conclusionText = computed(() => analysisAvailable.value
  ? sectionBody(props.analysis?.overview) : plainAnalysisText(props.analysis?.overview || props.analysis?.features))
const welding = computed(() => props.weldingReport && !props.analysis?.cache_note && props.analysis?.data_version === props.weldingReport.data_version
  ? props.weldingReport : null)
const weldingMetrics = computed(() => welding.value ? weldingDailyKpis(welding.value).map((metric, index) => ({
  ...metric,
  icon: ['tasks', 'ruler', 'grid', 'clock'][index],
  values: weldingMetricSeries(welding.value, metric.key),
  display: typeof metric.value === 'number' ? metric.value.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) : metric.value ?? '—',
})) : [])
</script>

<template>
  <section class="panel analysis-panel" aria-live="polite">
    <div class="analysis-panel-head">
      <div class="analysis-panel-title">
        <span class="analysis-panel-icon"><AppIcon name="sparkles" size="21" tone="current" /></span>
        <div>
          <h2>智能分析</h2>
        </div>
      </div>
      <div class="analysis-actions">
        <span v-if="analysis && (!analysisAvailable || historical || analysis.cached)" class="analysis-mode" :class="{ model: analysisAvailable, unavailable: !analysisAvailable }"
          :title="historical ? analysis.cache_note || '分析依据为原生成时的数据，不代表当前报表' : undefined">{{ historical ? '历史统计' : !analysisAvailable ? '智能分析暂不可用' : '已缓存' }}</span>
        <NButton attr-type="button" class="analysis-reload" :disabled="loading || !ready" @click="emit('reload')" :loading="loading && !analysis">
          <AppIcon v-if="!loading || analysis" name="activity" :size="14" tone="current" />
          {{ loading && !analysis ? (readingLatest ? '读取中' : '分析中') : actionLabel }}
        </NButton>
      </div>
    </div>

    <div v-if="loading && !analysis" class="analysis-state">{{ readingLatest ? '正在读取最近一次已完成的分析…' : '正在整理报表指标并生成分析…' }}</div>
    <NAlert v-else-if="error" :type="analysis || error.includes('正在等待成功') ? 'warning' : 'error'" class="analysis-error" role="alert">
      <span>{{ error }}</span><NButton attr-type="button" @click="emit('retry')">重试</NButton>
    </NAlert>
    <template v-if="analysis">
      <CuttingAnalysisBrief v-if="analysis.brief && analysisAvailable" :brief="analysis.brief" :facts="analysis.facts" :generated-at="analysis.generated_at" :leadership-report="historical ? null : leadershipReport" />
      <template v-else>
      <section class="analysis-conclusion" :class="{ 'analysis-conclusion--report': analysisAvailable }" aria-labelledby="analysis-conclusion-title">
        <span class="analysis-conclusion__icon"><AppIcon name="sparkles" :size="31" tone="light" /></span>
        <div class="analysis-conclusion__copy">
          <span>分析结论 <small v-if="analysisAvailable">AI 生成</small></span>
          <p v-if="welding" class="analysis-scope">{{ welding.query.start }} 至 {{ welding.query.end }}</p>
          <h3 id="analysis-conclusion-title">{{ conclusionTitle }}</h3>
          <p>{{ conclusionText }}</p>
        </div>
      </section>

      <template v-if="analysisAvailable">
      <div v-if="showMetrics && weldingMetrics.length" class="analysis-facts analysis-facts--welding" aria-label="关键指标">
        <article v-for="metric in weldingMetrics" :key="metric.key">
          <span class="analysis-fact-icon"><AppIcon :name="metric.icon" :size="21" tone="current" /></span>
          <div><span>{{ metric.title }}</span><strong>{{ metric.display }}<small v-if="typeof metric.value === 'number'"> {{ metric.unit }}</small></strong></div>
          <MetricSparkline v-if="metric.values.filter(value => value !== null).length > 1" class="analysis-sparkline"
            :values="metric.values" :label="`${metric.title}每日趋势`" :variant="metric.key === 'job_count' ? 'bar' : 'line'" />
        </article>
      </div>
      <div v-else-if="showMetrics && analysis.facts?.length" class="analysis-facts" aria-label="关键指标">
        <article v-for="(fact, index) in analysis.facts" :key="fact.id ?? undefined">
          <span class="analysis-fact-icon"><AppIcon :name="['tasks','ruler','clock','chart','trend','database'][index % 6]" :size="19" tone="current" /></span>
          <div>
            <span :title="fact.label">{{ compactAnalysisFactLabel(fact.label, fact.value) }}</span>
            <strong :title="formatAnalysisText(fact.value)">{{ compactAnalysisFactValue(formatAnalysisText(fact.value)) }}</strong>
          </div>
        </article>
      </div>

      <div v-if="analysis.features || analysis.alerts" class="analysis-section-heading"><div><h3>关键发现</h3></div></div>
      <div class="analysis-grid">
        <article v-for="section in [
          { key: 'features', title: '变化情况', icon: 'trend' },
          { key: 'alerts', title: '需要关注', icon: 'alert' },
        ].filter(section => section.key === 'features' ? analysis?.features : analysis?.alerts)" :key="section.key"
          :class="{ 'analysis-grid-alert': section.key === 'alerts' }">
          <header><h3><AppIcon :name="section.icon" size="20" tone="current" />{{ section.title }}</h3></header>
          <div class="analysis-card-copy">
            <h4>{{ sectionLead(section.key === 'features' ? analysis.features : analysis.alerts, section.title) }}</h4>
            <p>{{ sectionBody(section.key === 'features' ? analysis.features : analysis.alerts) }}</p>
          </div>
        </article>
      </div>
      <template v-if="analysis.suggestions">
        <div class="analysis-section-heading"><div><h3>建议跟进</h3></div></div>
        <div class="analysis-grid analysis-followup">
          <article><h3><AppIcon name="check" size="20" tone="current" />{{ sectionLead(analysis.suggestions) }}</h3><p>{{ sectionBody(analysis.suggestions) }}</p></article>
        </div>
      </template>
      </template>
      <NCollapse v-if="analysis.facts?.length || welding?.meta.notices.length" class="analysis-evidence"><NCollapseItem name="evidence"><template #header><AppIcon name="database" :size="17" tone="current" />分析依据<span v-if="analysis.facts?.length"> · 查看模型输入数据（{{ analysis.facts.length }} 项）</span></template>
        <ul v-if="welding?.meta.notices.length" class="analysis-notices"><li v-for="notice in welding.meta.notices" :key="notice">{{ notice }}</li></ul>
        <div class="evidence-list">
          <article v-for="fact in analysis.facts" :key="`evidence-${fact.id}`">
            <strong>{{ fact.id }} · {{ fact.label }}</strong>
            <span>{{ formatAnalysisText(fact.value) }}<template v-if="fact.unit"> {{ fact.unit }}</template></span>
            <small>来源：{{ fact.source || (historical ? '原分析输入（来源未记录）' : '当前报表数据') }}</small>
          </article>
        </div>
      </NCollapseItem></NCollapse>
      </template>
      <p class="analysis-time">生成时间：{{ analysis.generated_at || '--' }}</p>
    </template>
    <div v-else-if="!loading && !error" class="analysis-state">{{ emptyMessage }}</div>
    <slot name="fallback" />
  </section>
</template>

<style scoped>
.analysis-panel {
  --analysis-blue:color-mix(in srgb,var(--analysis-accent) 80%,var(--text-color-1));
  --analysis-green:color-mix(in srgb,rgb(var(--success-color)) 45%,var(--text-color-1));
  container:analysis-panel / inline-size; overflow:hidden; margin-bottom:0; padding:0;
  border:var(--border-width) solid var(--analysis-border); border-radius:var(--report-panel-radius);
  background:var(--analysis-panel-bg); box-shadow:var(--analysis-shadow);
}
.analysis-panel-head{min-height:76px;display:flex;align-items:center;justify-content:space-between;gap:var(--space-6);padding:var(--space-4);border-bottom:var(--border-width) solid var(--analysis-border)}
.analysis-panel-title{display:flex;align-items:center;gap:var(--space-3)}
.analysis-panel-icon{width:var(--analysis-icon-size);height:var(--analysis-icon-size);display:grid;place-items:center;flex:none;color:var(--analysis-blue);border-radius:var(--report-panel-radius);background:color-mix(in srgb,var(--analysis-accent) 12%,var(--analysis-surface))}
.analysis-panel-head h2{margin:var(--space-half) 0 0;color:var(--text-color-1);font-size:var(--font-emphasis)}
.analysis-actions{display:flex;align-items:center;gap:var(--space-2);flex-shrink:0}.analysis-actions button,.analysis-error button{min-height:var(--control-height-sm)!important;padding:0 var(--space-3)!important}
.analysis-mode{display:inline-flex;align-items:center;gap:var(--space-2);padding:var(--space-2) var(--space-3);color:var(--analysis-blue);border:var(--border-width) solid var(--theme-border-color);border-radius:var(--radius-pill);background:rgb(var(--info-color) / .1);font-weight:700;white-space:normal;overflow-wrap:anywhere;max-width:100%}.analysis-mode.model{color:var(--analysis-green);border-color:color-mix(in srgb,rgb(var(--success-color)) 26%,var(--analysis-surface));background:color-mix(in srgb,rgb(var(--success-color)) 9%,var(--analysis-surface))}
.analysis-mode.unavailable{color:rgb(var(--warning-color));background:rgb(var(--warning-color) / .1)}
.analysis-reload :deep(.n-button__content) { gap:var(--gap-compact); }
.analysis-state{padding:var(--space-10) var(--space-6);color:var(--text-color-2);text-align:center;background:rgb(var(--container-bg-color))}.analysis-error{display:flex;align-items:center;justify-content:center;gap:var(--space-4);margin:var(--space-6);padding:var(--space-1) 0;color:rgb(var(--error-color));}
.analysis-conclusion {
  position:relative; isolation:isolate; display:flex; align-items:flex-start; gap:var(--space-3);
  margin:var(--space-3); padding:var(--inset-compact) var(--space-4); overflow:hidden; border:var(--border-width) solid var(--theme-border-color);
  border-radius:var(--report-panel-radius); background:rgb(var(--container-bg-color)); box-shadow:var(--theme-shadow);
}
.analysis-conclusion--report {
  border-color:color-mix(in srgb,var(--analysis-accent) 22%,var(--analysis-surface));
  background:linear-gradient(105deg,var(--analysis-hero-start),var(--analysis-hero-end));
  box-shadow:none;
}
.analysis-conclusion--report::before {
  content:''; position:absolute; z-index:-1; inset:0 0 0 auto; width:34%;
  background:linear-gradient(95deg,var(--analysis-hero-end),transparent 46%),
    url('../assets/home-laser-cutting.webp') 78% 57% / auto 165% no-repeat;
}
.analysis-conclusion__icon,.analysis-fact-icon {
  display:grid; place-items:center; flex:none; width:var(--analysis-icon-size); height:var(--analysis-icon-size); border-radius:var(--analysis-icon-radius);
  color:var(--analysis-blue); background:color-mix(in srgb,var(--analysis-accent) 11%,var(--analysis-surface));
}
.analysis-conclusion__copy { min-width:0; max-width:62%; overflow-wrap:anywhere; }
.analysis-conclusion__copy > span,.analysis-scope { color:var(--text-color-2); font-size:var(--font-auxiliary); }
.analysis-conclusion__copy > span small { margin-left:var(--gap-compact); color:var(--analysis-blue); font-size:inherit; }
.analysis-conclusion h3 { margin:var(--space-1) 0; font-size:var(--font-title); line-height:1.4; }
.analysis-conclusion p { margin:0; color:var(--text-color-2); line-height:1.65; }
.analysis-section-heading { margin:var(--space-3) var(--space-3) var(--space-2); padding-left:var(--space-2); border-left:var(--analysis-heading-accent) solid var(--analysis-accent); }
.analysis-section-heading h3 { margin:0; font-size:var(--font-section-title); }
.analysis-facts,.analysis-grid { display:grid; gap:var(--space-3); padding:0 var(--space-3) var(--space-3); }
.analysis-facts { grid-template-columns:repeat(3,minmax(0,1fr)); }
.analysis-facts--welding { grid-template-columns:repeat(4,minmax(0,1fr)); }
.analysis-facts article,.analysis-grid article,.analysis-evidence {
  min-width:0; padding:var(--space-3); border:var(--border-width) solid var(--theme-border-color);
  border-radius:var(--report-panel-radius); background:var(--analysis-surface);
}
.analysis-facts article,.analysis-evidence { box-shadow:var(--analysis-shadow); }
.analysis-facts article { display:grid; grid-template-columns:var(--analysis-icon-size) minmax(0,1fr); align-items:center; gap:var(--space-2); }
.analysis-facts article > div { min-width:0; overflow-wrap:anywhere; }
.analysis-facts article > div > span { font-size:var(--font-auxiliary); color:var(--text-color-2); }
.analysis-facts strong { display:block; font-size:var(--font-kpi-value); line-height:1.2; font-variant-numeric:tabular-nums; }
.analysis-facts small { font-size:var(--font-auxiliary); }
.analysis-sparkline { grid-column:1/-1; width:var(--analysis-spark-width); height:var(--analysis-spark-height); justify-self:end; --kpi-color:var(--analysis-accent); }
.analysis-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
.analysis-grid article { border-top:var(--analysis-accent-width) solid var(--analysis-accent); box-shadow:none; }
.analysis-grid article:only-child,.analysis-followup article { grid-column:1/-1; }
.analysis-grid .analysis-grid-alert { border-top-color:var(--analysis-warning-accent); }
.analysis-followup article { border-top:var(--border-width) solid var(--theme-border-color); border-left:var(--analysis-accent-width) solid var(--analysis-accent); }
.analysis-grid h3 { display:flex; align-items:center; gap:var(--gap-action); margin:0 0 var(--gap-compact); font-size:var(--font-emphasis); }
.analysis-grid h3 .app-icon { color:var(--analysis-blue); flex:none; }
.analysis-grid h4 { margin:0 0 var(--space-1); font-size:var(--font-body); overflow-wrap:anywhere; }
.analysis-grid p { margin:0; color:var(--text-color-2); line-height:1.65; overflow-wrap:anywhere; white-space:pre-wrap; }
.analysis-grid p:empty { display:none; }
.analysis-evidence { margin:0 var(--space-3) var(--space-3); }
.analysis-notices { padding-left:var(--space-5); line-height:1.65; }
.evidence-list { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--space-2) var(--space-4); }
.evidence-list article { min-width:0; display:grid; gap:var(--space-1); overflow-wrap:anywhere; font-size:var(--font-auxiliary); }
.evidence-list article small { color:var(--text-color-2); }
.analysis-time{margin:0;padding:0 var(--space-4) var(--space-4);color:var(--text-color-2);text-align:right;font-size:var(--font-auxiliary)}
@media(max-width:720px) {
  .analysis-panel-head { align-items:flex-start; flex-direction:column; gap:var(--space-3); }
  .analysis-actions { width:100%; justify-content:space-between; flex-wrap:wrap; }
}
@container analysis-panel (max-width:850px) {
  .analysis-facts { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .analysis-conclusion--report::before { opacity:.24; }
  .analysis-conclusion__copy { max-width:100%; }
}
@container analysis-panel (max-width:540px) {
  .analysis-conclusion--report::before { opacity:.2; width:48%; }
  .analysis-conclusion__copy { max-width:100%; }
  .analysis-conclusion h3 { font-size:var(--font-section-title); }
  .analysis-facts article { --analysis-icon-size:30px; padding:var(--space-2); }
  .analysis-facts strong { font-size:var(--font-lead); }
  .analysis-grid,.evidence-list { grid-template-columns:1fr; }
}
</style>
