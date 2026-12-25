<script setup lang="ts">
import { computed, ref, shallowRef, useId } from 'vue'
import { parseDate } from '@internationalized/date'
import type { DateRange } from 'reka-ui'
import { useMediaQuery } from '@vueuse/core'
import { CalendarDays, ChevronDown, X } from '@lucide/vue'
import { Popover, PopoverTrigger, PopoverContent } from '@/components/ui/popover'
import { RangeCalendar } from '@/components/ui/range-calendar'
import { Button } from '@/components/ui/button'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { reportToday } from '@/api/reportDates'
import { inclusiveDays, periodAnchors, reportCalendarOptions, usePeriodPopover } from './reportPeriod'
import { formatChineseDate } from '@/utils/dateDisplay'

const props = defineProps({
  startDate: { type: String, required: true },
  endDate: { type: String, required: true },
  anchorDate: { type: String, default: '' },
  disabled: Boolean,
  maxDays: { type: Number, default: 366 },
})
const emit = defineEmits<{ 'update:startDate': [date: string]; 'update:endDate': [date: string]; apply: [period: { startDate: string; endDate: string; preset: string }]; 'validation-error': [message: string] }>()
const { trigger, open, setOpen, closePanel } = usePeriodPopover(props, resetDraft)
const draft = shallowRef<DateRange>({ start: undefined, end: undefined })
const validationError = ref('')
const valueId = useId()
const wide = useMediaQuery('(min-width: 768px)')

const presets = computed(() => {
  const end = parseDate(props.anchorDate || props.endDate || reportToday())
  const { month, quarter, previousMonth, previousMonthEnd } = periodAnchors(end)
  return [
    { id: 'single', label: '单日', start: end, end },
    { id: 'last7', label: '最近 7 天', start: end.subtract({ days: 6 }), end },
    { id: 'last30', label: '最近 30 天', start: end.subtract({ days: 29 }), end },
    { id: 'month', label: '本月', start: month, end },
    { id: 'previous_month', label: '上月', start: previousMonth, end: previousMonthEnd },
    { id: 'quarter', label: '本季度', start: quarter, end },
    { id: 'previous_quarter', label: '上季度', start: quarter.subtract({ months: 3 }), end: quarter.subtract({ days: 1 }) },
  ].filter(item => inclusiveDays(item.start, item.end) <= props.maxDays)
})

function matchingPreset(start?: string, end?: string) {
  return presets.value.find(item => item.start.toString() === start && item.end.toString() === end)
}
const draftPreset = computed(() => matchingPreset(draft.value.start?.toString(), draft.value.end?.toString()))
const buttonLabel = computed(() => {
  const prefix = matchingPreset(props.startDate, props.endDate)?.label || '自定义'
  const period = props.startDate === props.endDate
    ? formatChineseDate(props.startDate)
    : `${formatChineseDate(props.startDate)} 至 ${formatChineseDate(props.endDate)}`
  return `${prefix} · ${period}`
})

function selectRange({ start, end }: DateRange) {
  draft.value = { start, end }
  validationError.value = ''
}

function resetDraft() {
  selectRange({
    start: props.startDate ? parseDate(props.startDate) : undefined,
    end: props.endDate ? parseDate(props.endDate) : undefined,
  })
}

function applyPeriod() {
  const { start, end = start } = draft.value
  if (!start || !end || end.compare(start) < 0 || inclusiveDays(start, end) > props.maxDays) {
    validationError.value = !start || !end ? '请选择统计日期'
      : end.compare(start) < 0 ? '结束日期不能早于开始日期' : `查询区间最长为 ${props.maxDays} 天`
    emit('validation-error', validationError.value)
    return
  }
  const startDate = start.toString()
  const endDate = end.toString()
  emit('update:startDate', startDate)
  emit('update:endDate', endDate)
  emit('validation-error', '')
  emit('apply', { startDate, endDate, preset: matchingPreset(startDate, endDate)?.id || 'custom' })
  closePanel()
}
</script>

<template>
  <div class="report-period-picker" :class="{ 'is-open': open }">
    <span class="report-period-picker__label"><CalendarDays :size="14" />统计区间</span>
    <Popover :open="open" @update:open="setOpen">
      <PopoverTrigger as-child>
        <Button ref="trigger" type="button" variant="outline" class="report-period-picker__trigger"
          :title="buttonLabel" :aria-disabled="disabled || undefined" aria-label="选择报表统计区间" :aria-describedby="valueId">
          <span :id="valueId" class="report-period-picker__value truncate">{{ buttonLabel }}</span>
          <ChevronDown class="size-4 text-muted-foreground transition-transform" :class="{ 'rotate-180': open }" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="center" :side-offset="8" :collision-padding="12"
        class="max-h-(--reka-popover-content-available-height) w-auto overflow-auto rounded-xl p-0 shadow-lg">
        <header class="flex items-center gap-4 border-b py-2 pr-2 pl-4 text-sm">
          <strong class="font-medium">选择报表统计区间</strong>
          <span v-if="Number.isFinite(maxDays)" class="text-muted-foreground text-xs">最长 {{ maxDays }} 天</span>
          <Button variant="ghost" size="icon-sm" type="button" class="ml-auto" aria-label="关闭区间选择" @click="closePanel()"><X /></Button>
        </header>
        <div class="flex flex-col sm:flex-row">
          <ToggleGroup type="single" :model-value="draftPreset?.id ?? ''" size="sm" :spacing="1" aria-label="快捷区间"
            class="grid w-full grid-cols-3 content-start items-stretch rounded-none border-b p-2 sm:flex sm:w-auto sm:flex-col sm:border-r sm:border-b-0">
            <ToggleGroupItem v-for="item in presets" :key="item.id" :value="item.id"
              class="px-2 text-xs sm:justify-start sm:px-3 sm:text-[13px]" @click="selectRange(item)">{{ item.label }}</ToggleGroupItem>
          </ToggleGroup>
          <RangeCalendar :model-value="draft" v-bind="reportCalendarOptions" :number-of-months="wide ? 2 : 1"
            class="mx-auto [&_td:has([data-outside-view])]:invisible" @update:model-value="selectRange" />
        </div>
        <footer class="flex flex-wrap items-center justify-end gap-2 border-t p-3">
          <div class="mr-auto text-xs tabular-nums" aria-live="polite">
            <p v-if="validationError" class="text-destructive" role="alert">{{ validationError }}</p>
            <template v-else-if="draft.start">
              {{ formatChineseDate(draft.start.toString()) }}
              <template v-if="draft.end && draft.end.compare(draft.start)"> 至 {{ formatChineseDate(draft.end.toString()) }}</template>
              <span v-if="draft.end" class="ml-1 text-muted-foreground">共 {{ inclusiveDays(draft.start, draft.end) }} 天</span>
              <span v-else class="block text-muted-foreground">继续选择结束日，或直接应用单日</span>
            </template>
            <span v-else>请选择统计日期</span>
          </div>
          <Button variant="outline" size="sm" type="button" @click="closePanel()">取消</Button>
          <Button size="sm" type="button" @click="applyPeriod">应用</Button>
        </footer>
      </PopoverContent>
    </Popover>
  </div>
</template>

<style scoped>
.report-period-picker { position:relative; min-width:0; width:100%; grid-column:span 2; }
.report-period-picker__label { display:flex; align-items:center; gap:var(--gap-icon); margin-bottom:var(--form-label-gap); color:var(--text-color-2); font-size:var(--font-control); font-weight:500; }
.report-period-picker__trigger { width:100%; height:var(--control-height); min-width:0; }
.report-period-picker__trigger[aria-disabled="true"] { cursor:not-allowed; opacity:.5; }
@media (max-width:560px) { .report-period-picker { grid-column:auto; } }
</style>
