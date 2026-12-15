<script setup lang="ts">
import { computed } from 'vue'
import AppIcon from '../AppIcon.vue'
import MetricSparkline from '../MetricSparkline.vue'
import type { WorkshopResult } from '../../types/reports'

const props = defineProps<{ result: WorkshopResult; loading: boolean }>()
const rateFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

function formatRate(value: number | null) {
  return value == null ? '--' : rateFormat.format(value)
}

const workshopMetrics = computed(() => {
  const taskCount = Math.max(0, Number(props.result.report?.item_count || 0))
  const confirmedCount = Math.max(0, Number(props.result.report?.confirmed_count || 0))
  return {
    taskCount,
    confirmedCount,
    pendingCount: Math.max(0, taskCount - confirmedCount),
    projectCount: props.result.report?.project_count ?? null,
    confirmationRate: taskCount ? Math.round((confirmedCount / taskCount) * 1000) / 10 : null,
  }
})
const workshopMetricSeries = computed(() => {
  const rows = props.result.trend || []
  return {
    tasks: rows.map((row) => row.task_count),
    pending: rows.map((row) => row.pending_count),
    confirmed: rows.map((row) => row.confirmed_count),
    projects: rows.map((row) => row.project_count),
    confirmationRate: rows.map((row) => row.confirmation_rate),
  }
})
</script>

<template>
  <section class="report-kpi-grid report-kpi-grid--five" aria-label="车间任务概况" :aria-busy="loading">
    <article class="workshop-kpi report-kpi-card kpi-blue">
      <span class="report-kpi-card__icon"><AppIcon name="tasks" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">全部任务</span><p><strong>{{ result.report ? workshopMetrics.taskCount : '--' }}</strong> <small>项</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.tasks" label="每日任务数量趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-amber">
      <span class="report-kpi-card__icon"><AppIcon name="clock" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">待确认</span><p><strong>{{ result.report ? workshopMetrics.pendingCount : '--' }}</strong> <small>项</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.pending" label="每日待确认任务趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-green">
      <span class="report-kpi-card__icon"><AppIcon name="check" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">已确认</span><p><strong>{{ result.report ? workshopMetrics.confirmedCount : '--' }}</strong> <small>项</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.confirmed" label="每日已确认任务趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-red">
      <span class="report-kpi-card__icon"><AppIcon name="briefcase" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">涉及工程</span><p><strong>{{ workshopMetrics.projectCount ?? '--' }}</strong> <small v-if="workshopMetrics.projectCount != null">个</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.projects" label="每日涉及工程趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-violet">
      <span class="report-kpi-card__icon"><AppIcon name="activity" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">确认率</span><p><strong>{{ formatRate(workshopMetrics.confirmationRate) }}</strong> <small v-if="workshopMetrics.confirmationRate != null">%</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.confirmationRate" label="每日任务确认率趋势" />
    </article>
  </section>
</template>

<style scoped>
.workshop-kpi {
  --kpi-color:rgb(var(--info-color)); --kpi-soft:rgb(var(--info-color) / .1);
  transition:transform .18s ease,box-shadow .18s ease;
  animation:surface-in .42s cubic-bezier(.2,.75,.25,1) both;
}
.workshop-kpi:hover { transform:var(--kpi-hover-transform); box-shadow:var(--theme-shadow); }
.workshop-kpi:nth-child(2) { animation-delay:.04s; }
.workshop-kpi:nth-child(3) { animation-delay:.08s; }
.workshop-kpi:nth-child(4) { animation-delay:.12s; }
.workshop-kpi:nth-child(5) { animation-delay:.16s; }
.workshop-kpi.kpi-amber { --kpi-color:rgb(var(--warning-color)); --kpi-soft:rgb(var(--warning-color) / .1); }
.workshop-kpi.kpi-green { --kpi-color:rgb(var(--success-color)); --kpi-soft:rgb(var(--success-color) / .1); }
.workshop-kpi.kpi-red { --kpi-color:var(--text-color-3); }
.workshop-kpi.kpi-violet { --kpi-color:rgb(var(--primary-color)); --kpi-soft:rgb(var(--primary-color) / .1); }
.workshop-kpi:hover .report-kpi-card__icon { transform:scale(1.08) rotate(-3deg); }
.workshop-kpi .report-kpi-card__trend { opacity:.72; align-self:end; }
@media(prefers-reduced-motion:reduce){.workshop-kpi{animation:none}.workshop-kpi{transition:none}}
</style>
