<script setup lang="ts">
import { computed } from 'vue'
import AppIcon from '@/components/common/AppIcon.vue'
import MetricSparkline from '@/components/common/MetricSparkline.vue'
import type { WorkshopResult } from '../../types/reports'

const props = defineProps<{ result: WorkshopResult; loading: boolean }>()
const rateFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

function formatRate(value: number | null | undefined) {
  return value == null ? '--' : rateFormat.format(value)
}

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
      <div><span class="report-kpi-card__label">全部任务</span><p><strong>{{ result.report?.item_count ?? '--' }}</strong> <small>项</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.tasks" label="每日任务数量趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-amber">
      <span class="report-kpi-card__icon"><AppIcon name="clock" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">待确认</span><p><strong>{{ result.report?.pending_count ?? '--' }}</strong> <small>项</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.pending" label="每日待确认任务趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-green">
      <span class="report-kpi-card__icon"><AppIcon name="check" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">已确认</span><p><strong>{{ result.report?.confirmed_count ?? '--' }}</strong> <small>项</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.confirmed" label="每日已确认任务趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-red">
      <span class="report-kpi-card__icon"><AppIcon name="briefcase" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">涉及工程</span><p><strong>{{ result.report?.project_count ?? '--' }}</strong> <small v-if="result.report?.project_count != null">个</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.projects" label="每日涉及工程趋势" />
    </article>
    <article class="workshop-kpi report-kpi-card kpi-violet">
      <span class="report-kpi-card__icon"><AppIcon name="activity" size="22" tone="current" /></span>
      <div><span class="report-kpi-card__label">确认率</span><p><strong>{{ formatRate(result.report?.confirmation_rate) }}</strong> <small v-if="result.report?.confirmation_rate != null">%</small></p></div>
      <MetricSparkline class="report-kpi-card__trend" variant="bar" :values="workshopMetricSeries.confirmationRate" label="每日任务确认率趋势" />
    </article>
  </section>
</template>

<style scoped>
.workshop-kpi {
  --kpi-color:rgb(var(--info-color)); --kpi-soft:rgb(var(--info-color) / .1);
}
.workshop-kpi.kpi-amber { --kpi-color:rgb(var(--warning-color)); --kpi-soft:rgb(var(--warning-color) / .1); }
.workshop-kpi.kpi-green { --kpi-color:rgb(var(--success-color)); --kpi-soft:rgb(var(--success-color) / .1); }
.workshop-kpi.kpi-red { --kpi-color:var(--text-color-3); }
.workshop-kpi.kpi-violet { --kpi-color:rgb(var(--primary-color)); --kpi-soft:rgb(var(--primary-color) / .1); }
.workshop-kpi .report-kpi-card__trend { opacity:.72; align-self:end; }
</style>
