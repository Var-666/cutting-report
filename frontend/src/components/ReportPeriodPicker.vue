<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'

import { computed, nextTick, onDeactivated, ref, useId, useTemplateRef, watch } from 'vue'
import { formatChineseDate } from '../utils/dateDisplay'
import AppDatePicker from './AppDatePicker.vue'
import AppIcon from './AppIcon.vue'
import { NPopover, NButton } from 'naive-ui'

const props = defineProps({
  startDate: { type: String, required: true },
  endDate: { type: String, required: true },
  anchorDate: { type: String, default: '' },
  disabled: Boolean,
  maxDays: { type: Number, default: 366 },
})
const emit = defineEmits<{ 'update:startDate': [date: string]; 'update:endDate': [date: string]; apply: [period: { startDate: string; endDate: string; preset: string }]; 'validation-error': [message: string] }>()

const trigger = ref<InstanceType<typeof NButton> | null>(null)
const panel = useTemplateRef<HTMLElement>('panel')
const calendarHost = useTemplateRef<HTMLElement>('calendarHost')
const startPicker = useTemplateRef('startPicker')
const endPicker = useTemplateRef('endPicker')
const open = ref(false)
const draftStart = ref(props.startDate)
const draftEnd = ref(props.endDate)
const startCalendarOpen = ref(false)
const endCalendarOpen = ref(false)
const validationError = ref('')
const panelId = useId()
const calendarHostId = useId()
const labelId = useId()
const valueId = useId()

function parseDate(value: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '')
  if (!match) return null
  const result = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])))
  return Number.isNaN(result.getTime()) ? null : result
}

function formatDate(value: Date) {
  const year = value.getUTCFullYear()
  const month = String(value.getUTCMonth() + 1).padStart(2, '0')
  const day = String(value.getUTCDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function addDays(value: Date, days: number) {
  const result = new Date(value)
  result.setUTCDate(result.getUTCDate() + days)
  return result
}

function monthStart(value: Date) {
  return new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), 1))
}

function quarterStart(value: Date) {
  return new Date(Date.UTC(
    value.getUTCFullYear(),
    Math.floor(value.getUTCMonth() / 3) * 3,
    1,
  ))
}

function inclusiveDays(start: Date, end: Date) {
  return Math.round((end.getTime() - start.getTime()) / 86400000) + 1
}

const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' })
const anchor = computed(() => parseDate(props.anchorDate || props.endDate || today) || parseDate(today)!)
const presets = computed(() => {
  const end = anchor.value
  const currentMonthStart = monthStart(end)
  const previousMonthEnd = addDays(currentMonthStart, -1)
  const currentQuarterStart = quarterStart(end)
  const previousQuarterEnd = addDays(currentQuarterStart, -1)
  return [
    { id: 'single', label: '单日', start: end, end },
    { id: 'last7', label: '最近 7 天', start: addDays(end, -6), end },
    { id: 'last30', label: '跨月·近 30 天', start: addDays(end, -29), end },
    { id: 'month', label: '本月', start: currentMonthStart, end },
    {
      id: 'previous_month',
      label: '上月',
      start: monthStart(previousMonthEnd),
      end: previousMonthEnd,
    },
    { id: 'quarter', label: '本季度', start: currentQuarterStart, end },
    {
      id: 'previous_quarter',
      label: '上季度',
      start: quarterStart(previousQuarterEnd),
      end: previousQuarterEnd,
    },
  ].filter(item => inclusiveDays(item.start, item.end) <= props.maxDays).map((item) => ({
    ...item,
    start: formatDate(item.start),
    end: formatDate(item.end),
  }))
})

function matchingPreset(start: string, end: string) {
  return presets.value.find((item) => item.start === start && item.end === end) || null
}

const currentPreset = computed(() => matchingPreset(props.startDate, props.endDate))
const draftPreset = computed(() => matchingPreset(draftStart.value, draftEnd.value))
const buttonLabel = computed(() => {
  const prefix = currentPreset.value?.label || '自定义'
  const period = props.startDate === props.endDate
    ? formatChineseDate(props.startDate)
    : `${formatChineseDate(props.startDate)} 至 ${formatChineseDate(props.endDate)}`
  return `${prefix} · ${period}`
})

function showPanel() {
  if (props.disabled) return
  draftStart.value = props.startDate
  draftEnd.value = props.endDate
  validationError.value = ''
  open.value = true
}

function closePanel({ focus = false } = {}) {
  if (!open.value) return
  open.value = false
  startCalendarOpen.value = false
  endCalendarOpen.value = false
  validationError.value = ''
  if (focus) nextTick(() => trigger.value?.$el.focus({ preventScroll: true })).catch(reportAsyncError)
}

function selectPreset(item: { start: string; end: string }) {
  draftStart.value = item.start
  draftEnd.value = item.end
  validationError.value = ''
}

function validate() {
  const start = parseDate(draftStart.value)
  const end = parseDate(draftEnd.value)
  if (!start || !end) return '请选择完整的开始和结束日期'
  if (end < start) return '结束日期不能早于开始日期'
  if (inclusiveDays(start, end) > props.maxDays) return `查询区间最长为 ${props.maxDays} 天`
  return ''
}

function applyPeriod() {
  validationError.value = validate()
  if (validationError.value) {
    emit('validation-error', validationError.value)
    return
  }
  emit('update:startDate', draftStart.value)
  emit('update:endDate', draftEnd.value)
  emit('validation-error', '')
  emit('apply', {
    startDate: draftStart.value,
    endDate: draftEnd.value,
    preset: draftPreset.value?.id || 'custom',
  })
  closePanel({ focus: true })
}

function handleClickoutside(event: MouseEvent) {
  if (event.target instanceof Node && calendarHost.value?.contains(event.target)) return
  closePanel()
}

function handleEscape(event: KeyboardEvent) {
  if (!open.value) return
  event.stopPropagation()
  if (event.repeat) return
  if (!startCalendarOpen.value && !endCalendarOpen.value) {
    closePanel({ focus: true })
    return
  }
  const activePicker = startCalendarOpen.value ? startPicker : endPicker
  startCalendarOpen.value = false
  endCalendarOpen.value = false
  nextTick(() => activePicker.value?.focus()).catch(reportAsyncError)
}

watch([open, panel], ([shown, element]) => {
  if (shown) element?.focus({ preventScroll: true })
}, { flush: 'post' })

watch(() => props.disabled, (disabled) => {
  if (disabled) closePanel()
})

onDeactivated(closePanel)
</script>

<template>
  <div class="report-period-picker" :class="{ 'is-open': open }">
    <span :id="labelId" class="report-period-picker__label"><AppIcon name="calendar" size="13" tone="current" />统计区间</span>
    <Teleport to="body">
      <div :id="calendarHostId" ref="calendarHost" @keydown.esc.capture="handleEscape"></div>
    </Teleport>
    <NPopover :show="open" trigger="manual" placement="bottom-end" :show-arrow="false" :on-clickoutside="handleClickoutside" :style="{ width: 'min(470px, calc(100vw - 2 * var(--gap-content)))', padding: 0, maxHeight: 'calc(100vh - 2 * var(--gap-content))', overflow: 'auto' }">
    <template #trigger>
    <NButton
      ref="trigger"
      attr-type="button"
      class="report-period-picker__trigger"
      :title="buttonLabel"
      :aria-disabled="disabled || undefined"
      aria-haspopup="dialog"
      :aria-labelledby="`${labelId} ${valueId}`"
      :aria-expanded="open"
      :aria-controls="open ? panelId : undefined"
      @click="open ? closePanel() : showPanel()"
      @keydown.esc.capture="handleEscape"
    >
      <span :id="valueId" class="report-period-picker__value">{{ buttonLabel }}</span><i aria-hidden="true"></i>
    </NButton>
    </template>
      <section
        :id="panelId"
        ref="panel"
        class="report-period-picker__panel"
        role="dialog"
        aria-modal="false"
        aria-label="选择报表统计区间"
        tabindex="-1"
        @keydown.esc.capture="handleEscape"
      >
        <header>
          <strong>选择统计区间</strong>
          <NButton attr-type="button" aria-label="关闭区间选择" @click="closePanel({ focus: true })">×</NButton>
        </header>

        <div class="report-period-picker__presets" aria-label="快捷区间">
          <NButton
            v-for="item in presets"
            :key="item.id"
            attr-type="button"
            :class="{ selected: draftPreset?.id === item.id }" :type="draftPreset?.id === item.id ? 'primary' : 'default'"
            @click="selectPreset(item)"
          >{{ item.label }}</NButton>
        </div>

        <div class="report-period-picker__dates">
          <label><span>开始日期</span><AppDatePicker ref="startPicker" v-model="draftStart" v-model:open="startCalendarOpen" :to="`#${calendarHostId}`" required /></label>
          <label><span>结束日期</span><AppDatePicker ref="endPicker" v-model="draftEnd" v-model:open="endCalendarOpen" :to="`#${calendarHostId}`" required /></label>
        </div>
        <p v-if="validationError" class="report-period-picker__error" role="alert">{{ validationError }}</p>
        <p v-else class="report-period-picker__hint">包含开始日和结束日，最长 {{ maxDays }} 天。</p>

        <footer>
          <NButton attr-type="button" @click="closePanel({ focus: true })">取消</NButton>
          <NButton attr-type="button" class="primary" @click="applyPeriod" type="primary">应用</NButton>
        </footer>
      </section>
    </NPopover>
  </div>
</template>

<style scoped>
.report-period-picker { position:relative; min-width:0; width:100%; grid-column:span 2; }
.report-period-picker__label { display:flex; align-items:center; gap:var(--gap-icon); margin-bottom:var(--form-label-gap); color:var(--text-color-2); font-size:var(--font-control); font-weight:700; letter-spacing:var(--query-label-tracking); }
.report-period-picker__trigger { width:100%; height:var(--control-height); min-width:0; }
.report-period-picker__trigger[aria-disabled="true"] { cursor:not-allowed; opacity:var(--n-opacity-disabled); }
.report-period-picker__trigger :deep(.n-button__content) { min-width:0; width:100%; justify-content:space-between; }
.report-period-picker__value { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.report-period-picker__panel { --picker-inset-x:17px; --picker-inset-y:15px; min-width:0; }
.report-period-picker__panel > header { display:flex; align-items:center; justify-content:space-between; gap:var(--space-4); padding:var(--picker-inset-y) var(--picker-inset-x); border-bottom:var(--border-width) solid var(--theme-border-color); }
.report-period-picker__panel > header strong { color:var(--navy); font-size:var(--font-section-title); }
.report-period-picker__panel > header button { min-width:var(--control-height-sm); min-height:var(--control-height-sm); padding:0; }
.report-period-picker__presets { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:var(--gap-action); padding:var(--picker-inset-y) var(--picker-inset-x) var(--space-2); }
.report-period-picker__dates { display:grid; grid-template-columns:1fr 1fr; gap:11px; padding:var(--gap-content) var(--picker-inset-x) var(--space-2); }
.report-period-picker__dates label { min-width:0; }
.report-period-picker__dates label > span { display:block; margin-bottom:var(--form-label-gap); color:var(--text-color-2); font-size:var(--font-control); font-weight:700; }
.report-period-picker__hint,.report-period-picker__error { min-height:20px; margin:3px var(--picker-inset-x) var(--space-2); font-size:var(--font-auxiliary); line-height:1.55; }
.report-period-picker__hint { color:var(--text-color-2); }
.report-period-picker__error { color:rgb(var(--error-color)); }
.report-period-picker__panel > footer { display:flex; justify-content:flex-end; gap:var(--action-row-gap); padding:var(--space-3) var(--picker-inset-x) var(--picker-inset-y); border-top:var(--border-width) solid var(--theme-border-color); }
.report-period-picker__panel > footer button { min-width:82px; min-height:var(--control-height); }
@media (max-width:560px) {
  .report-period-picker { grid-column:auto; }
  .report-period-picker__presets { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .report-period-picker__dates { grid-template-columns:1fr; }
}
</style>
