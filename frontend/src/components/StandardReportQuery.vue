<script setup lang="ts">
import type { ExportFormat } from '../types/api'

import type { PropType } from 'vue'

import { computed, nextTick } from 'vue'
import { NButton } from 'naive-ui'
import AppIcon from './AppIcon.vue'
import ReportExportMenu from './ReportExportMenu.vue'
import ReportPeriodPicker from './ReportPeriodPicker.vue'

const props = defineProps({
  startDate: { type: String, required: true },
  endDate: { type: String, required: true },
  anchorDate: { type: String, default: '' },
  maxDays: { type: Number, default: 366 },
  periodOnly: Boolean,
  chartType: { type: String, default: 'bar_line' },
  chartOptions: {
    type: Array as PropType<{ value: string; label: string }[]>,
    default: () => [
      { value: 'bar_line', label: '柱线组合' },
      { value: 'bar', label: '柱状图' },
      { value: 'line', label: '折线图' },
      { value: 'area', label: '面积图' },
    ],
  },
  loading: Boolean,
  showLoading: { type: Boolean, default: true },
  hasData: Boolean,
  dateDirty: Boolean,
  appliedRange: { type: String, default: '' },
  exportDisabled: Boolean,
  exporting: Boolean,
  ariaLabel: { type: String, default: '报表查询条件' },
})

const emit = defineEmits<{ 'update:startDate': [date: string]; 'update:endDate': [date: string]; 'update:chartType': [chart: string]; submit: []; export: [format: ExportFormat]; 'validation-error': [message: string] }>()

const startDateModel = computed({
  get: () => props.startDate,
  set: (value) => emit('update:startDate', value),
})
const endDateModel = computed({
  get: () => props.endDate,
  set: (value) => emit('update:endDate', value),
})
const chartTypeModel = computed({
  get: () => props.chartType,
  set: (value) => emit('update:chartType', value),
})

function submit() {
  if (!props.loading) emit('submit')
}

async function applyPeriod() {
  await nextTick()
  submit()
}
</script>

<template>
  <section class="standard-report-query-shell" :class="{ 'standard-report-query-shell--period-only': periodOnly }">
    <form class="standard-report-query" :class="{ 'standard-report-query--filters': $slots.filters && !periodOnly, 'standard-report-query--period-only': periodOnly }" :aria-label="ariaLabel" :aria-busy="loading" @submit.prevent="submit">
      <div class="standard-report-query__period">
        <ReportPeriodPicker
          v-model:start-date="startDateModel"
          v-model:end-date="endDateModel"
          :anchor-date="anchorDate"
          :max-days="maxDays"
          :disabled="loading"
          @apply="applyPeriod"
          @validation-error="emit('validation-error', $event)"
        />
        <p v-if="dateDirty && !loading" class="standard-report-query__pending" role="status" aria-live="polite" :title="hasData ? appliedRange : undefined"><slot name="pending">{{ hasData && appliedRange ? `仍显示 ${appliedRange}` : '所选区间尚未成功查询' }}</slot></p>
      </div>
      <div v-if="!periodOnly" class="standard-report-query__filters">
        <slot name="filters">
          <label class="standard-report-query__field">
            <span><AppIcon name="chart" size="13" tone="current" />图表类型</span>
            <AppSelect v-model="chartTypeModel">
              <option v-for="option in chartOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
            </AppSelect>
          </label>
        </slot>
      </div>
      <NButton class="standard-report-query__submit" type="primary" attr-type="submit" :aria-disabled="loading || undefined">
        <span v-if="loading && showLoading" class="spinner"></span>
        <AppIcon v-else name="search" size="15" tone="current" />
        {{ loading && showLoading ? '查询中' : dateDirty ? '应用筛选' : hasData ? '更新报表' : '查询报表' }}
      </NButton>
      <div v-if="!periodOnly" class="standard-report-query__export">
        <slot name="export">
          <ReportExportMenu :disabled="exportDisabled" :loading="exporting" @select="emit('export', $event as ExportFormat)" />
        </slot>
      </div>
    </form>
  </section>
</template>

<style scoped>
.standard-report-query-shell { min-width:0; max-width:850px; container-type:inline-size; }
.standard-report-query-shell:has(> .standard-report-query--filters) { max-width:964px; }
.standard-report-query-shell--period-only { max-width:448px; }
.standard-report-query { width:100%; display:grid; grid-template-columns:minmax(0,1fr) 110px 110px 132px; grid-template-areas:"period filters query export"; align-items:start; gap:var(--space-2); margin:0; padding:0; border:0; background:transparent; box-shadow:none; }
.standard-report-query__period { grid-area:period; min-width:0; max-width:448px; }
.standard-report-query :deep(.report-period-picker) { display:grid; grid-template-rows:var(--space-4) var(--control-height); align-self:start; row-gap:var(--space-2); }
.standard-report-query__pending { min-height:16px; display:flex; align-items:center; gap:6px; margin:5px 0 0; color:var(--text-color-1); font-size:var(--font-control); font-weight:600; line-height:16px; contain:inline-size; }
.standard-report-query__pending::before { width:6px; height:6px; flex:0 0 auto; border-radius:50%; background:rgb(var(--warning-color)); box-shadow:var(--theme-shadow); content:""; }
.standard-report-query__filters { grid-area:filters; min-width:0; }
.standard-report-query__filters :deep(.standard-report-query__field) { min-width:0; display:grid; grid-template-rows:var(--space-4) var(--control-height); row-gap:var(--space-2); }
.standard-report-query__filters :deep(.standard-report-query__field > span),
.standard-report-query :deep(.report-period-picker__label) { height:16px; display:flex; align-items:center; gap:var(--space-1); margin:0; color:rgb(var(--info-color)); font-size:var(--font-control); font-weight:700; line-height:16px; letter-spacing:.12px; }
.standard-report-query__filters :deep(.app-select) { width:100%; height:var(--control-height); }
/* Override Naive's inline control tokens and legacy picker geometry within the query bar. */
.standard-report-query :deep(.n-base-selection),
.standard-report-query__filters :deep(.n-input) { --n-height:var(--control-height)!important; }
.standard-report-query__filters :deep(.n-base-selection),
.standard-report-query__filters :deep(.n-input) { --n-color:rgb(var(--info-color) / .1)!important; }
.standard-report-query__filters :deep(.n-input) { border-radius:var(--control-radius); font-size:var(--font-control); }
.standard-report-query :deep(.report-period-picker__trigger),
.standard-report-query__filters :deep(.n-base-selection) { width:100%; height:var(--control-height)!important; min-height:var(--control-height)!important; border-color:var(--theme-border-color); border-radius:var(--control-radius)!important; color:var(--text-color-1); font-size:var(--font-control); font-weight:600; }
.standard-report-query :deep(.report-period-picker__trigger),
.standard-report-query :deep(.report-period-picker__trigger:hover) { border-color:var(--theme-border-color); background:rgb(var(--info-color) / .1); }
.standard-report-query__submit { grid-area:query; width:100%; height:var(--control-height); min-height:var(--control-height); align-self:start; margin-top:var(--space-6); padding:0 var(--space-3); border-radius:var(--control-radius); font-size:var(--font-control); }
.standard-report-query__submit[aria-disabled="true"] { opacity:var(--n-opacity-disabled); cursor:not-allowed; }
.standard-report-query__export { grid-area:export; align-self:start; margin-top:var(--space-6); }
.standard-report-query__export :deep(.n-base-selection) { height:var(--control-height); min-height:var(--control-height); border-radius:var(--control-radius); font-size:var(--font-control); font-weight:700; }
@container (max-width:599px) {
  .standard-report-query { grid-template-columns:minmax(0,1fr) 110px 132px; grid-template-areas:"period period period" "filters query export"; }
}
@container (max-width:440px) {
  .standard-report-query { grid-template-columns:minmax(0,1fr) minmax(0,1fr); grid-template-areas:"period period" "filters filters" "query export"; }
  .standard-report-query :deep(.report-period-picker) { grid-template-rows:var(--space-4) auto; }
  .standard-report-query :deep(.report-period-picker__trigger) { height:auto!important; padding-block:var(--space-1); }
  .standard-report-query :deep(.report-period-picker__value) { white-space:normal; overflow-wrap:anywhere; text-align:start; line-height:1.35; }
  .standard-report-query__submit,.standard-report-query__export { margin-top:0; }
}
@container (max-width:360px) {
  .standard-report-query { grid-template-columns:1fr; grid-template-areas:"period" "filters" "query" "export"; }
}
.standard-report-query--filters { grid-template-columns:minmax(0,1fr) 110px 132px; grid-template-areas:"period filters filters" ". query export"; }
.standard-report-query--filters .standard-report-query__filters { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--space-2); }
.standard-report-query--filters .standard-report-query__submit,
.standard-report-query--filters .standard-report-query__export { margin-top:0; }
@container (min-width:780px) {
  .standard-report-query--filters { grid-template-columns:minmax(0,1fr) 224px 110px 132px; grid-template-areas:"period filters query export"; }
  .standard-report-query--filters .standard-report-query__submit,
  .standard-report-query--filters .standard-report-query__export { margin-top:var(--space-6); }
}
.standard-report-query--period-only { grid-template-columns:minmax(0,1fr) 110px; grid-template-areas:"period query"; }
.standard-report-query--period-only .standard-report-query__submit { margin-top:var(--space-6); }
</style>
