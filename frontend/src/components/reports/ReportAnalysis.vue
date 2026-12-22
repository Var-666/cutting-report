<script setup lang="ts">
import { FileText, RotateCw } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import type { DistributionItem, ProfileCuttingReport, TaskEnergyReport, WorkshopReportInfo, WorkshopTrend } from '@/api/generated/types.gen'
import type { AnalysisResult, LeadershipPeriodRecord } from '@/types/reports'
import type { WeldingAnalysisReport } from '@/types/welding'
import { computed } from 'vue'
import AppIcon from '@/components/common/AppIcon.vue'
import CuttingAnalysisBrief from './CuttingAnalysisBrief.vue'
import { formatChineseDateTime } from '@/utils/dateDisplay'
import { formatDeviceDisplay } from '@/utils/deviceDisplay.ts'
import { stripAnalysisFactIds } from '@/utils/analysisReferences.ts'

type AppliedTotal = {
  task_count: number | null
  cut_length_m: number | null
  groove_length_m: number | null
  work_time_seconds: number | null
}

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
  dailyRecords?: LeadershipPeriodRecord[]
  monthlyRecords?: LeadershipPeriodRecord[]
  appliedTotal?: AppliedTotal | null
  workshopTrend?: WorkshopTrend[]
  workshopReport?: WorkshopReportInfo | null
  workshopDuration?: DistributionItem[]
  energyReport?: TaskEnergyReport | null
  profileReport?: ProfileCuttingReport | null
}>(), {
  readingLatest: false,
  error: '',
  actionLabel: '重新分析',
  emptyMessage: '报表数据加载后将自动生成分析。',
  dailyRecords: () => [],
  monthlyRecords: () => [],
  appliedTotal: null,
  workshopTrend: () => [],
  workshopReport: null,
  workshopDuration: () => [],
  energyReport: null,
  profileReport: null,
})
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
const briefMeta = computed(() => {
  const scope = (props.analysis?.display ?? props.analysis?.brief)?.scope
  if (!scope) return ''
  const period = scope.period_start === scope.period_end
    ? scope.period_start
    : `${scope.period_start} 至 ${scope.period_end}`
  return [scope.line_name, period].filter(Boolean).join(' · ')
})
const briefOngoing = computed(() => Boolean(
  props.analysis?.display?.scope.ongoing
  || props.analysis?.display?.notices.includes('周期未结束')
  || (!props.analysis?.display && props.analysis?.brief?.data_quality.some(item => item.includes('当前统计周期尚未结束'))),
))
const generatedClock = computed(() => {
  const raw = props.analysis?.generated_at
  if (!raw) return ''
  const match = raw.match(/[T\s](\d{1,2}:\d{2})/)
  return match ? match[1] : formatChineseDateTime(raw, '')
})
</script>

<template>
  <section class="analysis-panel" aria-live="polite">
    <div class="analysis-panel-head">
      <div class="analysis-panel-title">
        <span class="analysis-panel-icon" aria-hidden="true"><FileText :size="13" /></span>
        <h2>智能分析</h2>
        <template v-if="analysisAvailable && briefMeta">
          <span class="analysis-meta-sep">/</span>
          <span class="analysis-meta-text">{{ briefMeta }}</span>
        </template>
        <span v-if="analysisAvailable && briefOngoing" class="analysis-ongoing">
          <i aria-hidden="true" />周期未结束
        </span>
      </div>
      <div class="analysis-actions">
        <span
          v-if="analysis && (!analysisAvailable || historical || analysis.cached)"
          class="analysis-mode"
          :class="{ unavailable: !analysisAvailable }"
          :title="historical ? analysis.cache_note || '分析依据为原生成时的数据，不代表当前报表' : undefined"
        >
          {{ historical ? '历史统计' : !analysisAvailable ? '智能分析暂不可用' : `已缓存${generatedClock ? ` · ${generatedClock}` : ''}` }}
        </span>
        <span v-else-if="analysis?.generated_at" class="analysis-mode">
          {{ generatedClock || formatChineseDateTime(analysis.generated_at) }}
        </span>
        <button
          type="button"
          data-slot="analysis-reload"
          class="analysis-reload"
          :disabled="loading || !ready"
          @click="emit('reload')"
        >
          <RotateCw :size="13" :class="{ 'animate-spin': loading && !analysis }" />
          <span>{{ loading && !analysis ? (readingLatest ? '读取中' : '分析中') : actionLabel }}</span>
        </button>
      </div>
    </div>

    <div v-if="loading && !analysis" class="analysis-state">{{ readingLatest ? '正在读取最近一次已完成的分析…' : '正在整理报表指标并生成分析…' }}</div>
    <FeedbackAlert v-else-if="error" :severity="analysis || error.includes('正在等待成功') ? 'warning' : 'error'" class="analysis-error" role="alert">
      <span>{{ error }}</span><Button variant="outline" type="button" @click="emit('retry')">重试</Button>
    </FeedbackAlert>
    <template v-if="analysis">
      <CuttingAnalysisBrief
        v-if="analysisAvailable && (analysis.display || analysis.brief)"
        :brief="analysis.brief"
        :display="analysis.display"
        :daily-records="dailyRecords"
        :monthly-records="monthlyRecords"
        :applied-total="appliedTotal"
        :workshop-trend="workshopTrend"
        :workshop-report="workshopReport"
        :workshop-duration="workshopDuration"
        :energy-report="energyReport"
        :welding-report="welding"
        :profile-report="profileReport"
        :generated-at="analysis.generated_at"
      />
      <template v-else>
      <section class="analysis-conclusion" :class="{ 'analysis-conclusion--report': analysisAvailable }" aria-labelledby="analysis-conclusion-title">
        <span class="analysis-conclusion__icon"><AppIcon name="sparkles" :size="20" tone="current" /></span>
        <div class="analysis-conclusion__copy">
          <span>分析结论 <small v-if="analysisAvailable">AI 生成</small></span>
          <p v-if="welding && !analysis.features && !analysis.alerts" class="analysis-scope">{{ welding.query.start }} 至 {{ welding.query.end }}</p>
          <h3 id="analysis-conclusion-title">{{ conclusionTitle }}</h3>
          <p>{{ conclusionText }}</p>
        </div>
      </section>

      <template v-if="analysisAvailable">
      <div v-if="analysis.features || analysis.alerts" class="analysis-memo">
        <article v-for="section in [
          { title: '变化情况', tone: 'teal', text: analysis.features },
          { title: '需要关注', tone: 'amber', text: analysis.alerts },
        ]" :key="section.title" class="analysis-memo-row" :class="{ 'is-warn': section.tone === 'amber' }">
          <span class="analysis-memo-key" :class="section.tone"><i aria-hidden="true" />{{ section.title }}</span>
          <div class="analysis-memo-body">
            <h4>{{ sectionLead(section.text, '暂无相关分析') }}</h4>
            <p v-if="sectionBody(section.text)">{{ sectionBody(section.text) }}</p>
          </div>
        </article>
        <article class="analysis-memo-row">
          <span class="analysis-memo-key sky"><i aria-hidden="true" />周期说明</span>
          <div class="analysis-memo-body">
            <p v-if="welding">{{ welding.query.start }} 至 {{ welding.query.end }}，按作业结束时间统计。</p>
            <p v-else-if="historical">本次分析对应历史报表，后续更新的记录未计入。</p>
            <p v-else>本次分析仅覆盖所选周期内的记录。</p>
          </div>
        </article>
      </div>
      <div v-if="analysis.suggestions" class="analysis-followup">
        <h4>建议跟进</h4>
        <p><strong>{{ sectionLead(analysis.suggestions) }}</strong><span v-if="sectionBody(analysis.suggestions)"> — {{ sectionBody(analysis.suggestions) }}</span></p>
      </div>
      </template>
      <p class="analysis-time">生成时间：{{ formatChineseDateTime(analysis.generated_at) }}</p>
      </template>
    </template>
    <div v-else-if="!loading && !error" class="analysis-state">{{ emptyMessage }}</div>
    <slot name="fallback" />
  </section>
</template>

<style scoped>
.analysis-panel {
  --ap-card: light-dark(#ffffff, #1c1c1f);
  --ap-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --ap-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --ap-hover: light-dark(rgb(15 23 42 / .03), rgb(255 255 255 / .04));
  --ap-fg: light-dark(#111827, #f3f3f5);
  --ap-fg-2: light-dark(#374151, #d4d4d8);
  --ap-fg-3: light-dark(#525866, #9ca3af);
  --ap-teal: light-dark(#0d9488, #2dd4bf);
  --ap-teal-text: light-dark(#0f766e, #5eead4);
  --ap-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --ap-amber: light-dark(#d97706, #f59e0b);
  --ap-amber-text: light-dark(#b45309, #fbbf24);
  --ap-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .13));
  --ap-sky: light-dark(#0ea5e9, #38bdf8);
  --ap-shadow-sm: light-dark(0 1px 2px rgb(15 23 42 / .025), 0 1px 2px rgb(0 0 0 / .26));

  position: relative;
  container: analysis-panel / inline-size;
  overflow: hidden;
  margin-bottom: 0;
  padding: 0;
  border: 1px solid var(--ap-border);
  border-radius: 14px;
  background: var(--ap-card);
  box-shadow: var(--ap-shadow-sm);
  font-variant-numeric: tabular-nums lining-nums;
}
.analysis-panel::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 2px;
  background: var(--ap-teal);
  opacity: .75;
  pointer-events: none;
}

.analysis-panel-head {
  padding: 13px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--ap-border);
}
.analysis-panel-title { display: flex; align-items: center; gap: 9px; min-width: 0; flex-wrap: wrap; }
.analysis-panel-icon {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  display: grid;
  place-items: center;
  flex: none;
  background: var(--ap-teal-soft);
  color: var(--ap-teal-text);
}
.analysis-panel-head h2 { margin: 0; font-size: 15px; font-weight: 650; letter-spacing: -0.01em; color: var(--ap-fg); }
.analysis-meta-sep { color: var(--ap-border-strong); font-size: 12px; }
.analysis-meta-text { font-size: 12.5px; color: var(--ap-fg-3); font-weight: 500; }
.analysis-ongoing { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 550; color: var(--ap-amber-text); }
.analysis-ongoing i { width: 6px; height: 6px; border-radius: 99px; background: var(--ap-amber); }

.analysis-actions { display: flex; align-items: center; gap: 12px; flex-shrink: 0; }
.analysis-mode { color: var(--ap-fg-3); font-size: 12px; white-space: nowrap; }
.analysis-mode.unavailable { padding: 2px 8px; border-radius: 99px; color: var(--ap-amber-text); background: var(--ap-amber-soft); font-weight: 550; }
.analysis-reload {
  appearance: none;
  border: 1px solid var(--ap-border-strong);
  background: var(--ap-card);
  color: var(--ap-fg);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  height: 28px;
  padding: 0 11px;
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
}
.analysis-reload:hover:not(:disabled) { background: var(--ap-hover); }
.analysis-reload:disabled { opacity: .5; cursor: not-allowed; }

.analysis-state { padding: 40px 20px; color: var(--ap-fg-3); text-align: center; font-size: 13px; }
.analysis-error { display: flex; align-items: center; justify-content: center; gap: 12px; margin: 16px 20px; }

.analysis-conclusion { display: flex; align-items: flex-start; gap: 12px; padding: 18px 20px; }
.analysis-conclusion__icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: 8px;
  color: var(--ap-teal-text);
  background: var(--ap-teal-soft);
}
.analysis-conclusion__copy { min-width: 0; overflow-wrap: anywhere; }
.analysis-conclusion__copy > span, .analysis-scope { color: var(--ap-fg-3); font-size: 12px; }
.analysis-conclusion__copy > span small { margin-left: 6px; color: var(--ap-teal-text); font-weight: 600; }
.analysis-conclusion h3 { margin: 4px 0; font-size: 17px; font-weight: 650; line-height: 1.45; color: var(--ap-fg); }
.analysis-conclusion p { margin: 0; color: var(--ap-fg-2); font-size: 13px; line-height: 1.65; }

.analysis-memo { border-top: 1px solid var(--ap-border); padding: 0 20px; }
.analysis-memo-row { display: grid; grid-template-columns: 104px minmax(0, 1fr); gap: 14px; padding: 12px 0; align-items: baseline; }
.analysis-memo-row + .analysis-memo-row { border-top: 1px solid var(--ap-border); }
.analysis-memo-key { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; font-weight: 600; color: var(--ap-fg-2); white-space: nowrap; }
.analysis-memo-key i { width: 6px; height: 6px; border-radius: 99px; flex-shrink: 0; }
.analysis-memo-key.teal i { background: var(--ap-teal); }
.analysis-memo-key.amber i { background: var(--ap-amber); }
.analysis-memo-key.sky i { background: var(--ap-sky); }
.analysis-memo-row.is-warn .analysis-memo-key { color: var(--ap-amber-text); }
.analysis-memo-body h4 { margin: 0 0 2px; font-size: 13.5px; font-weight: 600; color: var(--ap-fg); }
.analysis-memo-body p { margin: 0; font-size: 13px; line-height: 1.65; color: var(--ap-fg-2); white-space: pre-wrap; }

.analysis-followup { border-top: 1px solid var(--ap-border); padding: 12px 20px; background: light-dark(#f9fafb, #222226); }
.analysis-followup h4 { margin: 0 0 4px; font-size: 12.5px; font-weight: 650; color: var(--ap-fg); }
.analysis-followup p { margin: 0; font-size: 13px; color: var(--ap-fg-2); line-height: 1.6; }

.analysis-time { margin: 0; padding: 10px 20px; border-top: 1px solid var(--ap-border); color: var(--ap-fg-3); text-align: right; font-size: 12px; }

@container analysis-panel (max-width: 640px) {
  .analysis-memo-row { grid-template-columns: 1fr; gap: 4px; }
}
</style>
