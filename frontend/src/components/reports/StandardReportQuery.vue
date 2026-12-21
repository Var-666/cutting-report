<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Spinner } from '@/components/ui/spinner'
import { Button } from '@/components/ui/button'
import type { ExportFormat } from '@/types/api'

import type { PropType } from 'vue'

import { computed, nextTick } from 'vue'
import AppIcon from '@/components/common/AppIcon.vue'
import ReportExportMenu from './ReportExportMenu.vue'
import ReportPeriodPicker from './ReportPeriodPicker.vue'

const props = defineProps({
  startDate: { type: String, required: true },
  endDate: { type: String, required: true },
  anchorDate: { type: String, default: '' },
  maxDays: { type: Number, default: 366 },
  periodOnly: Boolean,
  chartLabel: { type: String, default: '图表类型' },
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
  <section class="standard-report-query-shell">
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
        <p v-if="dateDirty && (!loading || hasData)" class="standard-report-query__pending status-indicator" role="status" aria-live="polite" :title="hasData ? appliedRange : undefined"><slot name="pending">{{ hasData && appliedRange ? `仍显示 ${appliedRange}` : '所选区间尚未成功查询' }}</slot></p>
      </div>
      <div v-if="!periodOnly" class="standard-report-query__filters">
        <slot name="filters">
          <Field class="standard-report-query__field" v-slot="{ controlId }">
            <FieldLabel :for="controlId"><AppIcon name="chart" size="13" tone="current" />{{ chartLabel }}</FieldLabel>
            <AppSelect :id="controlId" v-model="chartTypeModel" :aria-label="chartLabel">
              <option v-for="option in chartOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
            </AppSelect>
          </Field>
        </slot>
      </div>
      <Button class="standard-report-query__submit" type="submit" :aria-disabled="loading || undefined">
        <Spinner v-if="loading && showLoading" aria-hidden="true" />
        <AppIcon v-else name="search" size="15" tone="current" />
        {{ loading && (showLoading || dateDirty) ? '查询中' : dateDirty ? '应用筛选' : hasData ? '更新报表' : '查询报表' }}
      </Button>
      <div v-if="!periodOnly" class="standard-report-query__export">
        <slot name="export">
          <ReportExportMenu :disabled="exportDisabled" :loading="exporting" @select="emit('export', $event)" />
        </slot>
      </div>
    </form>
  </section>
</template>

<style scoped>
.standard-report-query-shell {
  --font-control: var(--font-body);
  --query-submit-width: 104px;
  --query-export-width: 132px;
  --query-label-height: 18px;
  min-width:0; container-type:inline-size;
}
.standard-report-query {
  display:grid; justify-content:end; align-items:start; gap:var(--space-2);
  grid-template-columns:minmax(0,max-content) 110px var(--query-submit-width) var(--query-export-width);
  grid-template-areas:"period filters query export";
  margin:0; padding:0; border:0; background:transparent; box-shadow:none;
}
.standard-report-query__period { grid-area:period; min-width:0; }
.standard-report-query :deep(.report-period-picker) { display:grid; grid-template-columns:minmax(0,1fr); grid-template-rows:var(--query-label-height) var(--control-height); align-self:start; row-gap:var(--space-2); }
.standard-report-query__pending { --status-dot-size:6px; min-height:var(--query-label-height); display:flex; align-items:center; gap:var(--gap-compact); margin:5px 0 0; color:rgb(var(--warning-color)); font-size:var(--font-control); font-weight:600; line-height:var(--query-label-height); contain:inline-size; }
.standard-report-query__filters { grid-area:filters; min-width:0; }
.standard-report-query__filters :deep(.standard-report-query__field) { min-width:0; display:grid; grid-template-rows:var(--query-label-height) var(--control-height); row-gap:var(--space-2); }
.standard-report-query__filters :deep(.standard-report-query__field > [data-slot="field-label"]),
.standard-report-query :deep(.report-period-picker__label) { height:var(--query-label-height); display:flex; align-items:center; gap:var(--space-1); margin:0; color:var(--muted-foreground); font-size:var(--font-auxiliary); font-weight:500; line-height:var(--query-label-height); letter-spacing:var(--query-label-tracking); }
.standard-report-query__filters :deep(.app-select) { width:100%; height:var(--control-height); }
.standard-report-query :deep([data-slot="input-group"]) { height:var(--control-height); background:var(--card); }
.standard-report-query :deep([data-slot="input"]),
.standard-report-query :deep([data-slot="select-trigger"]),
.standard-report-query :deep(.report-period-picker__trigger) { height:var(--control-height); font-size:var(--font-control); }
.standard-report-query :deep(.report-period-picker__trigger) {
  width:fit-content; max-width:100%; justify-content:space-between; padding-inline:10px;
  border-color:var(--input); background:var(--card); font-variant-numeric:tabular-nums;
}
.standard-report-query :deep(.report-period-picker__trigger:is(:hover,:focus-visible,[data-state="open"])) {
  border-color:var(--ring); background:var(--card);
}
.standard-report-query__submit { grid-area:query; width:100%; height:var(--control-height); min-height:var(--control-height); align-self:start; margin-top:calc(var(--query-label-height) + var(--space-2)); padding:0 var(--space-3); border-radius:var(--control-radius); font-size:var(--font-control); }
.standard-report-query__submit[aria-disabled="true"] { opacity:.5; cursor:not-allowed; }
.standard-report-query__export { grid-area:export; align-self:start; margin-top:calc(var(--query-label-height) + var(--space-2)); }
/* Reserve 358px for the longest period, 236px for actions and 24px for gaps. */
.standard-report-query--filters { grid-template-columns:minmax(0,max-content) clamp(224px, 100cqi - 618px, 300px) var(--query-submit-width) var(--query-export-width); }
.standard-report-query--filters .standard-report-query__filters { display:grid; grid-template-columns:minmax(0,108px) minmax(0,1fr); gap:var(--space-2); }
.standard-report-query--period-only { grid-template-columns:minmax(0,max-content) var(--query-submit-width); grid-template-areas:"period query"; }
@container (width < 842px) {
  .standard-report-query--filters {
    grid-template-columns:minmax(0,max-content) var(--query-submit-width) var(--query-export-width);
    grid-template-areas:"period filters filters" ". query export";
  }
  .standard-report-query--filters :is(.standard-report-query__submit,.standard-report-query__export) { margin-top:0; }
}
@container (width < 728px) {
  .standard-report-query:not(.standard-report-query--period-only, .standard-report-query--filters) {
    grid-template-columns:minmax(0,1fr) var(--query-submit-width) var(--query-export-width);
    grid-template-areas:"period period period" "filters query export";
  }
  .standard-report-query--filters {
    grid-template-columns:1fr var(--query-submit-width) var(--query-export-width);
    grid-template-areas:"period period period" "filters filters filters" ". query export";
  }
}
@container (max-width:440px) {
  .standard-report-query :deep(.report-period-picker) { grid-template-rows:var(--query-label-height) auto; }
  .standard-report-query :deep(.report-period-picker__trigger) { height:auto; min-height:var(--control-height); padding-block:var(--space-1); }
  .standard-report-query :deep(.report-period-picker__value) { white-space:normal; overflow-wrap:anywhere; text-align:start; line-height:1.35; }
  .standard-report-query:not(.standard-report-query--period-only) {
    grid-template-columns:repeat(2,minmax(0,1fr)); grid-template-areas:"period period" "filters filters" "query export";
  }
  .standard-report-query--period-only { grid-template-columns:1fr; grid-template-areas:"period" "query"; }
  .standard-report-query :is(.standard-report-query__submit,.standard-report-query__export) { margin-top:0; }
}
@container (max-width:360px) {
  .standard-report-query:not(.standard-report-query--period-only) { grid-template-columns:1fr; grid-template-areas:"period" "filters" "query" "export"; }
}
</style>
