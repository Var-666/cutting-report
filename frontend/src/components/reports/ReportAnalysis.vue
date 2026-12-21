<script setup lang="ts">
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import type { AnalysisResult } from '@/types/reports'
import type { WeldingAnalysisReport } from '@/types/welding'
import { computed } from 'vue'
import AppIcon from '@/components/common/AppIcon.vue'
import CuttingAnalysisBrief from './CuttingAnalysisBrief.vue'
import { formatChineseDateTime } from '@/utils/dateDisplay'
import { formatDeviceDisplay } from '@/utils/deviceDisplay.ts'
import { stripAnalysisFactIds } from '@/utils/analysisReferences.ts'

const props = withDefaults(defineProps<{
  analysis: AnalysisResult | null
  loading: boolean
  ready: boolean
  weldingReport?: WeldingAnalysisReport | null
  reportVersion?: string
  readingLatest?: boolean
  error?: string
  actionLabel?: string
  emptyMessage?: string
}>(), { readingLatest: false, error: '', actionLabel: '重新分析', emptyMessage: '报表数据加载后将自动生成分析。' })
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
        <span v-if="analysis && (!analysisAvailable || historical || analysis.cached)" class="analysis-mode" :class="{ unavailable: !analysisAvailable }"
          :title="historical ? analysis.cache_note || '分析依据为原生成时的数据，不代表当前报表' : undefined">{{ historical ? '历史统计' : !analysisAvailable ? '智能分析暂不可用' : '已缓存' }}</span>
        <Button variant="outline" type="button" class="analysis-reload" :disabled="loading || !ready" @click="emit('reload')" :loading="loading && !analysis">
          <AppIcon v-if="!loading || analysis" name="activity" :size="14" tone="current" />
          {{ loading && !analysis ? (readingLatest ? '读取中' : '分析中') : actionLabel }}
        </Button>
      </div>
    </div>

    <div v-if="loading && !analysis" class="analysis-state">{{ readingLatest ? '正在读取最近一次已完成的分析…' : '正在整理报表指标并生成分析…' }}</div>
    <FeedbackAlert v-else-if="error" :severity="analysis || error.includes('正在等待成功') ? 'warning' : 'error'" class="analysis-error" role="alert">
      <span>{{ error }}</span><Button variant="outline" type="button" @click="emit('retry')">重试</Button>
    </FeedbackAlert>
    <template v-if="analysis">
      <CuttingAnalysisBrief v-if="analysisAvailable && (analysis.display || analysis.brief)"
        :brief="analysis.brief" :display="analysis.display" />
      <template v-else>
      <section class="analysis-conclusion" :class="{ 'analysis-conclusion--report': analysisAvailable }" aria-labelledby="analysis-conclusion-title">
        <span class="analysis-conclusion__icon"><AppIcon name="sparkles" :size="31" tone="light" /></span>
        <div class="analysis-conclusion__copy">
          <span>分析结论 <small v-if="analysisAvailable">AI 生成</small></span>
          <p v-if="welding && !analysis.features && !analysis.alerts" class="analysis-scope">{{ welding.query.start }} 至 {{ welding.query.end }}</p>
          <h3 id="analysis-conclusion-title">{{ conclusionTitle }}</h3>
          <p>{{ conclusionText }}</p>
        </div>
      </section>

      <template v-if="analysisAvailable">
      <div v-if="analysis.features || analysis.alerts" class="analysis-section-heading"><div><h3>关键发现</h3></div></div>
      <div v-if="analysis.features || analysis.alerts" class="analysis-grid">
        <article v-for="section in [
          { title: '变化情况', icon: 'trend', text: analysis.features },
          { title: '需要关注', icon: 'alert', text: analysis.alerts },
        ]" :key="section.title" :class="{ 'analysis-grid-alert': section.icon === 'alert' }">
          <header><h3><AppIcon :name="section.icon" :size="20" tone="current" />{{ section.title }}</h3></header>
          <div class="analysis-card-copy">
            <h4>{{ sectionLead(section.text, '暂无相关分析') }}</h4>
            <p>{{ sectionBody(section.text) }}</p>
          </div>
        </article>
        <article>
          <header><h3><AppIcon name="calendar" :size="20" tone="current" />周期说明</h3></header>
          <p v-if="welding">{{ welding.query.start }} 至 {{ welding.query.end }}，按作业结束时间统计。</p>
          <p v-else-if="historical">本次分析对应历史报表，后续更新的记录未计入。</p>
          <p v-else>本次分析仅覆盖所选周期内的记录。</p>
        </article>
      </div>
      <template v-if="analysis.suggestions">
        <div class="analysis-section-heading"><div><h3>建议跟进</h3></div></div>
        <div class="analysis-grid analysis-followup">
          <article><h3><AppIcon name="check" size="20" tone="current" />{{ sectionLead(analysis.suggestions) }}</h3><p>{{ sectionBody(analysis.suggestions) }}</p></article>
        </div>
      </template>
      </template>
      </template>
      <p class="analysis-time">生成时间：{{ formatChineseDateTime(analysis.generated_at) }}</p>
    </template>
    <div v-else-if="!loading && !error" class="analysis-state">{{ emptyMessage }}</div>
    <slot name="fallback" />
  </section>
</template>

<style scoped>
.analysis-panel {
  --analysis-blue:color-mix(in srgb,var(--analysis-accent) 80%,var(--text-color-1));
  container:analysis-panel / inline-size; overflow:hidden; margin-bottom:0; padding:0;
  border:var(--panel-border); border-radius:var(--report-panel-radius);
  background:var(--analysis-panel-bg);
}
.analysis-panel-head{min-height:76px;display:flex;align-items:center;justify-content:space-between;gap:var(--space-6);padding:var(--space-4);border-bottom:var(--panel-border)}
.analysis-panel-title{display:flex;align-items:center;gap:var(--space-3)}
.analysis-panel-icon{width:var(--analysis-icon-size);height:var(--analysis-icon-size);display:grid;place-items:center;flex:none;color:var(--analysis-blue);border-radius:var(--report-panel-radius);background:color-mix(in srgb,var(--analysis-accent) 12%,var(--analysis-surface))}
.analysis-panel-head h2{margin:var(--space-half) 0 0;color:var(--text-color-1);font-size:var(--font-section-title)}
.analysis-actions{display:flex;align-items:center;gap:var(--space-2);flex-shrink:0}.analysis-actions button,.analysis-error button{min-height:var(--control-height-sm)!important;padding:0 var(--space-3)!important}
.analysis-mode{color:var(--text-color-2);font-size:var(--font-auxiliary);overflow-wrap:anywhere}
.analysis-mode.unavailable{padding:var(--space-1) var(--space-2);border-radius:var(--card-radius);color:rgb(var(--warning-color));background:rgb(var(--warning-color) / .1)}
.analysis-state{padding:var(--space-10) var(--space-6);color:var(--text-color-2);text-align:center;background:rgb(var(--container-bg-color))}.analysis-error{display:flex;align-items:center;justify-content:center;gap:var(--space-4);margin:var(--space-6);padding:var(--space-1) 0;color:rgb(var(--error-color));}
.analysis-conclusion {
  display:flex; align-items:flex-start; gap:var(--space-3);
  margin:var(--space-3); padding:var(--inset-compact) var(--space-4); overflow:hidden;
  border-radius:var(--report-panel-radius); background:rgb(var(--container-bg-color));
}
.analysis-conclusion--report { background:var(--analysis-summary-bg); }
.analysis-conclusion__icon {
  display:grid; place-items:center; flex:none; width:var(--analysis-icon-size); height:var(--analysis-icon-size); border-radius:var(--analysis-icon-radius);
  color:var(--analysis-blue); background:color-mix(in srgb,var(--analysis-accent) 11%,var(--analysis-surface));
}
.analysis-conclusion__copy { min-width:0; overflow-wrap:anywhere; }
.analysis-conclusion__copy > span,.analysis-scope { color:var(--text-color-2); font-size:var(--font-auxiliary); }
.analysis-conclusion__copy > span small { margin-left:var(--gap-compact); color:var(--analysis-blue); font-size:inherit; }
.analysis-conclusion h3 { margin:var(--space-1) 0; font-size:var(--font-section-title); line-height:24px; }
.analysis-conclusion p { margin:0; color:var(--text-color-2); line-height:1.65; }
.analysis-section-heading { margin:var(--space-3) var(--space-3) var(--space-2); padding-left:var(--space-2); border-left:var(--analysis-heading-accent) solid var(--analysis-accent); }
.analysis-section-heading h3 { margin:0; font-size:var(--font-section-title); }
.analysis-grid { display:grid; gap:var(--space-3); padding:0 var(--space-3) var(--space-3); }
.analysis-grid article {
  min-width:0; padding:var(--space-3);
  border-radius:var(--report-panel-radius); background:var(--analysis-surface);
}
.analysis-grid { grid-template-columns:repeat(3,minmax(0,1fr)); }
.analysis-grid article { border-top:var(--analysis-accent-width) solid var(--analysis-accent); box-shadow:none; }
.analysis-grid article:only-child,.analysis-followup article { grid-column:1/-1; }
.analysis-grid .analysis-grid-alert { border-top-color:var(--analysis-warning-accent); }
.analysis-followup article { border-top:var(--border-width) solid var(--theme-border-color); border-left:var(--analysis-accent-width) solid var(--analysis-accent); }
.analysis-grid h3 { display:flex; align-items:center; gap:var(--gap-action); margin:0 0 var(--gap-compact); font-size:var(--font-emphasis); }
.analysis-grid h3 .app-icon { color:var(--analysis-blue); flex:none; }
.analysis-grid h4 { margin:0 0 var(--space-1); font-size:var(--font-body); overflow-wrap:anywhere; }
.analysis-grid p { margin:0; color:var(--text-color-2); line-height:1.65; overflow-wrap:anywhere; white-space:pre-wrap; }
.analysis-grid p:empty { display:none; }
.analysis-time{margin:0;padding:0 var(--space-4) var(--space-4);color:var(--text-color-2);text-align:right;font-size:var(--font-auxiliary)}
@media(max-width:720px) {
  .analysis-panel-head { align-items:flex-start; flex-direction:column; gap:var(--space-3); }
  .analysis-actions { width:100%; justify-content:space-between; flex-wrap:wrap; }
}
@container analysis-panel (max-width:540px) {
  .analysis-conclusion h3 { font-size:var(--font-section-title); }
  .analysis-grid { grid-template-columns:1fr; }
}
</style>
