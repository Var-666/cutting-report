<script setup lang="ts">
import type { MarkingAnalysis } from '@/components/marking/analysis'
import { FileText, RotateCw } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import type { DistributionItem, ProfileCuttingReport, TaskEnergyReport, WorkshopReportInfo, WorkshopTrend } from '@/api/generated/types.gen'
import type { AnalysisResult, LeadershipPeriodRecord } from '@/types/reports'
import type { WeldingAnalysisReport } from '@/types/welding'
import { computed } from 'vue'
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
  markingAnalysis?: MarkingAnalysis | null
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

const analysisAvailable = computed(() => props.analysis?.mode === 'model' && props.analysis.status === 'success')
const historical = computed(() => Boolean(props.analysis && (props.analysis.cache_note ||
  ((props.reportVersion || props.weldingReport?.data_version) && props.analysis.data_version !== (props.reportVersion || props.weldingReport?.data_version)))))
const brief = computed(() => {
  const result = props.analysis
  if (!result || result.display || result.brief) return result?.brief
  const overview = plainAnalysisText(result.overview)
  const [lead] = overview.split(/[。；;！!？?]/, 1)
  const suggestion = plainAnalysisText(result.suggestions)
  return {
    headline: lead.trim() || '生产运行分析已完成',
    summary: overview.slice(lead.length + 1).trim(),
    findings: [
      { title: '变化情况', detail: plainAnalysisText(result.features), attention: false },
      { title: '需要关注', detail: plainAnalysisText(result.alerts), attention: true },
    ].filter(item => item.detail),
    actions: suggestion ? [{ title: suggestion, detail: '' }] : [],
    data_quality: [],
  }
})

// A historical analysis must never borrow the current report's chart or totals.
const evidence = computed(() => historical.value ? {} : {
  dailyRecords: props.dailyRecords,
  monthlyRecords: props.monthlyRecords,
  appliedTotal: props.appliedTotal,
  workshopTrend: props.workshopTrend,
  workshopReport: props.workshopReport,
  workshopDuration: props.workshopDuration,
  energyReport: props.energyReport,
  weldingReport: props.weldingReport,
  profileReport: props.profileReport,
})
const briefMeta = computed(() => {
  const scope = (props.markingAnalysis?.display ?? props.analysis?.display ?? props.analysis?.brief)?.scope
  if (!scope) return ''
  const period = scope.period_start === scope.period_end
    ? scope.period_start
    : `${scope.period_start} 至 ${scope.period_end}`
  return [scope.line_name, period].filter(Boolean).join(' · ')
})
const briefOngoing = computed(() => Boolean(
  props.markingAnalysis?.display.scope.ongoing || props.analysis?.display?.scope.ongoing
  || props.analysis?.display?.notices.includes('周期未结束')
  || (!props.analysis?.display && props.analysis?.brief?.data_quality.some(item => item.includes('当前统计周期尚未结束'))),
))
const generatedClock = computed(() => {
  const timestamp = formatChineseDateTime(props.analysis?.generated_at, '', 'Asia/Shanghai')
  return timestamp.match(/\d{2}:\d{2}/)?.[0] ?? timestamp
})
</script>

<template>
  <section class="analysis-panel" aria-live="polite">
    <div class="analysis-panel-head">
      <div class="analysis-panel-title">
        <span class="analysis-panel-icon" aria-hidden="true"><FileText :size="13" /></span>
        <h2>智能分析</h2>
        <template v-if="(analysisAvailable || markingAnalysis) && briefMeta">
          <span class="analysis-meta-sep">/</span>
          <span class="analysis-meta-text">{{ briefMeta }}</span>
        </template>
        <span v-if="(analysisAvailable || markingAnalysis) && briefOngoing" class="analysis-ongoing">
          <i aria-hidden="true" />周期未结束
        </span>
      </div>
      <div class="analysis-actions">
        <span v-if="markingAnalysis" class="analysis-mode">指标分析</span>
        <span
          v-if="analysis && (!analysisAvailable || historical || analysis.cached)"
          class="analysis-mode"
          :class="{ unavailable: !analysisAvailable }"
          :title="historical ? analysis.cache_note || '分析依据为原生成时的数据，不代表当前报表' : undefined"
        >
          {{ historical ? '历史统计' : !analysisAvailable ? '智能分析暂不可用' : `已缓存${generatedClock ? ` · ${generatedClock}` : ''}` }}
        </span>
        <span v-else-if="analysis?.generated_at" class="analysis-mode">
          {{ generatedClock || formatChineseDateTime(analysis.generated_at, '', 'Asia/Shanghai') }}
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
    <CuttingAnalysisBrief
      v-if="markingAnalysis || analysisAvailable"
      v-bind="evidence"
      :brief="brief"
      :display="markingAnalysis?.display ?? analysis?.display"
      :marking-analysis="markingAnalysis"
      :generated-at="analysis?.generated_at"
    />
    <div v-else-if="analysis" class="analysis-state" role="status">
      {{ plainAnalysisText(analysis.overview || analysis.features) || '智能分析暂不可用' }}
      <div v-if="analysis.generated_at">生成时间 {{ formatChineseDateTime(analysis.generated_at, '', 'Asia/Shanghai') }}</div>
    </div>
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
  --ap-fg-3: light-dark(#525866, #9ca3af);
  --ap-teal: light-dark(#0d9488, #2dd4bf);
  --ap-teal-text: light-dark(#0f766e, #5eead4);
  --ap-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --ap-amber: light-dark(#d97706, #f59e0b);
  --ap-amber-text: light-dark(#b45309, #fbbf24);
  --ap-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .13));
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
</style>
