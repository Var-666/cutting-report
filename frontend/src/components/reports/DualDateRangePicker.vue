<script setup lang="ts">
import { computed, ref, shallowReactive } from 'vue'
import { parseDate, isSameMonth } from '@internationalized/date'
import { useIntersectionObserver } from '@vueuse/core'
import { CalendarRoot, type DateValue } from 'reka-ui'
import {
  CalendarCell, CalendarCellTrigger, CalendarGrid, CalendarGridBody,
  CalendarGridHead, CalendarGridRow, CalendarHeadCell,
} from '@/components/ui/calendar'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { CalendarDays, ChevronDown } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { ButtonGroup } from '@/components/ui/button-group'
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { reportToday } from '@/api/reportDates'
import { inclusiveDays, periodAnchors, reportCalendarOptions, usePeriodPopover } from './reportPeriod'

const props = withDefaults(defineProps<{
  startDate: string
  endDate: string
  anchorDate?: string
  disabled?: boolean
  maxDays?: number
  align?: 'left' | 'right'
}>(), {
  anchorDate: '',
  disabled: false,
  maxDays: 366,
  align: 'right',
})

const emit = defineEmits<{
  'update:startDate': [date: string]
  'update:endDate': [date: string]
  apply: [period: { startDate: string; endDate: string; preset: string }]
  'validation-error': [message: string]
}>()

type Side = 'left' | 'right'
const { trigger, open, setOpen, closePanel } = usePeriodPopover(props, resetDraft)
const draftStart = ref(props.startDate)
const draftEnd = ref(props.endDate)
const startInput = ref(props.startDate)
const endInput = ref(props.endDate)
const startInvalid = ref(false)
const endInvalid = ref(false)
const today = computed(() => props.anchorDate || reportToday())
const anchor = computed(() => validDate(today.value) ?? parseDate(reportToday()))
const start = computed(() => validDate(draftStart.value))
const end = computed(() => validDate(draftEnd.value))
const visible = shallowReactive<Record<Side, DateValue>>({
  left: start.value ?? anchor.value,
  right: end.value ?? anchor.value,
})
const ymOpen = ref({ left: false, right: false })
const ymYear = ref({ left: visible.left.year, right: visible.right.year })

// 入口滚出视口时丢弃草稿，避免滚回后重新显示旧浮层。
useIntersectionObserver(() => open.value ? trigger.value?.$el : null, ([entry]) => {
  if (!entry.isIntersecting) setOpen(false)
})

function pad2(value: number) {
  return String(value).padStart(2, '0')
}

function validDate(value: string) {
  if (!/^[1-9]\d{3}-\d{2}-\d{2}$/.test(value)) return
  try {
    return parseDate(value)
  } catch (error) {
    if (error instanceof RangeError) return
    throw new Error('解析报表日期失败', { cause: error })
  }
}

const presets = computed(() => {
  const end = anchor.value
  const { month, quarter, previousMonth, previousMonthEnd } = periodAnchors(end)
  const yesterday = end.subtract({ days: 1 })
  return [
    { id: 'today', label: '今天', start: end, end },
    { id: 'yesterday', label: '昨天', start: yesterday, end: yesterday },
    { id: 'last7', label: '近 7 天', start: end.subtract({ days: 6 }), end },
    { id: 'last30', label: '近 30 天', start: end.subtract({ days: 29 }), end },
    { id: 'last90', label: '近 90 天', start: end.subtract({ days: 89 }), end },
    { id: 'month', label: '本月至今', start: month, end },
    { id: 'previous_month', label: '上月完整', start: previousMonth, end: previousMonthEnd },
    { id: 'quarter', label: '本季度至今', start: quarter, end },
    { id: 'ytd', label: '今年至今', start: month.set({ month: 1 }), end },
  ].filter(item => inclusiveDays(item.start, item.end) <= props.maxDays)
})

const invalidOrder = computed(() => !!start.value && !!end.value && start.value.compare(end.value) > 0)
const draftDays = computed(() => (!invalidOrder.value && start.value && end.value)
  ? inclusiveDays(start.value, end.value) : 0)
const overLimit = computed(() => !invalidOrder.value && draftDays.value > props.maxDays)
const applyDisabled = computed(() => invalidOrder.value || overLimit.value || startInvalid.value || endInvalid.value)
const showBand = computed(() => !invalidOrder.value && !isSameMonth(visible.left, visible.right))

function dayClasses(side: Side, day: DateValue) {
  if (!isSameMonth(day, visible[side])) return 'out'
  const iso = day.toString()
  const edge = iso === (side === 'left' ? draftStart.value : draftEnd.value)
  return {
    'is-edge': edge,
    'is-today': iso === today.value,
    'range-start': showBand.value && edge && side === 'left' && iso < draftEnd.value,
    'range-end': showBand.value && edge && side === 'right' && iso > draftStart.value,
    'in-range': showBand.value && draftStart.value < iso && iso < draftEnd.value,
  }
}

function yearOptions(side: Side) {
  const base = visible[side].year
  return [base - 2, base - 1, base, base + 1]
}

function shiftSide(side: Side, months: number) {
  ymOpen.value[side] = false
  visible[side] = visible[side].add({ months })
}

function toggleYm(side: Side) {
  ymOpen.value[side] = !ymOpen.value[side]
  ymYear.value[side] = visible[side].year
}

function selectMonth(side: Side, month: number) {
  visible[side] = visible[side].set({ year: ymYear.value[side], month, day: 1 })
  ymOpen.value[side] = false
}

function pickDay(side: Side, day: DateValue | undefined) {
  if (!day) return
  visible[side] = day
  ymOpen.value[side] = false
  if (side === 'left') {
    draftStart.value = day.toString()
    startInput.value = draftStart.value
    startInvalid.value = false
  } else {
    draftEnd.value = day.toString()
    endInput.value = draftEnd.value
    endInvalid.value = false
  }
}

function commitManual(side: Side) {
  const day = validDate((side === 'left' ? startInput.value : endInput.value).trim())
  if (day) pickDay(side, day)
  else if (side === 'left') startInvalid.value = true
  else endInvalid.value = true
}

function selectPreset(first: DateValue, last: DateValue) {
  pickDay('left', first)
  pickDay('right', last)
}

function swapDates() {
  if (start.value && end.value) selectPreset(end.value, start.value)
}

// 月初等日期可能同时命中多个快捷区间，提交仍按原有顺序取第一项。
const matchingPresets = computed(() => presets.value
  .filter(item => item.start.toString() === draftStart.value && item.end.toString() === draftEnd.value)
  .map(item => item.id))

function resetDraft() {
  draftStart.value = props.startDate
  draftEnd.value = props.endDate
  startInput.value = props.startDate
  endInput.value = props.endDate
  startInvalid.value = false
  endInvalid.value = false
  ymOpen.value = { left: false, right: false }
  visible.left = start.value ?? anchor.value
  visible.right = end.value ?? anchor.value
}

function applyPeriod() {
  commitManual('left')
  commitManual('right')
  if (startInvalid.value || endInvalid.value) {
    emit('validation-error', '请输入有效的 YYYY-MM-DD 日期')
    return
  }
  if (invalidOrder.value) {
    emit('validation-error', '结束日期不能早于开始日期')
    return
  }
  if (overLimit.value) {
    emit('validation-error', `查询区间最长为 ${props.maxDays} 天`)
    return
  }
  emit('update:startDate', draftStart.value)
  emit('update:endDate', draftEnd.value)
  emit('validation-error', '')
  emit('apply', { startDate: draftStart.value, endDate: draftEnd.value, preset: matchingPresets.value[0] || 'custom' })
  closePanel()
}
</script>

<template>
  <div class="drp-wrap">
    <Popover :open="open" @update:open="setOpen">
      <PopoverTrigger as-child>
        <Button variant="outline" size="sm"
          ref="trigger"
          type="button"
          data-slot="drp-trigger"
          class="drp-trigger"
          :class="{ 'is-open': open }"
          :disabled="disabled"
          aria-label="选择报表统计区间"
          @click.stop
        >
          <CalendarDays :size="14" class="drp-ico" />
          <span class="drp-val">
            <span>{{ startDate }}</span>
            <span class="drp-sep">至</span>
            <span>{{ endDate }}</span>
          </span>
          <ChevronDown :size="13" class="drp-chev" />
        </Button>
      </PopoverTrigger>
      <PopoverContent :align="align === 'left' ? 'start' : 'end'" :side-offset="6" :collision-padding="12"
        class="w-auto max-h-(--reka-popover-content-available-height) overflow-auto rounded-xl p-0"
        aria-label="日期区间选择" @open-auto-focus.prevent @click.stop>
        <div class="drp-pop">
          <div class="drp-body">
            <ToggleGroup type="multiple" :model-value="matchingPresets" orientation="vertical" size="sm" :spacing="1"
              class="drp-presets items-stretch rounded-none" aria-label="快捷区间">
              <div class="drp-preset-lbl">快捷区间</div>
              <ToggleGroupItem v-for="item in presets" :key="item.id" :value="item.id" data-slot="drp-preset"
                class="h-7 justify-start px-2 text-[12.5px] data-[state=on]:bg-(--d-teal-soft) data-[state=on]:text-(--d-teal-text)"
                @click="selectPreset(item.start, item.end)">{{ item.label }}</ToggleGroupItem>
            </ToggleGroup>

            <div class="drp-cals">
              <div class="drp-inputs">
                <InputGroup class="h-7 flex-1">
                  <InputGroupAddon class="pl-2 text-xs">开始</InputGroupAddon>
                  <InputGroupInput class="text-[12.5px] font-medium md:text-[12.5px]" :aria-invalid="startInvalid || invalidOrder"
                    v-model="startInput"
                    type="text"
                    maxlength="10"
                    placeholder="YYYY-MM-DD"
                    aria-label="开始日期输入"
                    @blur="commitManual('left')"
                    @keydown.enter.prevent="commitManual('left')"
                  />
                </InputGroup>
                <span class="drp-inputs-sep">至</span>
                <InputGroup class="h-7 flex-1">
                  <InputGroupAddon class="pl-2 text-xs">结束</InputGroupAddon>
                  <InputGroupInput class="text-[12.5px] font-medium md:text-[12.5px]" :aria-invalid="endInvalid || invalidOrder"
                    v-model="endInput"
                    type="text"
                    maxlength="10"
                    placeholder="YYYY-MM-DD"
                    aria-label="结束日期输入"
                    @blur="commitManual('right')"
                    @keydown.enter.prevent="commitManual('right')"
                  />
                </InputGroup>
              </div>

              <div class="drp-panes">
                <div v-for="side in (['left', 'right'] as const)" :key="side" class="drp-pane">
                  <div class="drp-pane-role">
                    <strong>{{ side === 'left' ? '开始日期' : '结束日期' }}</strong>
                    <span class="drp-role-val">{{ side === 'left' ? draftStart : draftEnd }}</span>
                  </div>
                  <div class="drp-nav">
                    <ButtonGroup :aria-label="side === 'left' ? '开始日期向前翻页' : '结束日期向前翻页'">
                      <Button variant="outline" size="xs" class="w-6 p-0" data-slot="drp-nav" :aria-label="side === 'left' ? '开始日期上一年' : '结束日期上一年'" @click="shiftSide(side, -12)">«</Button>
                      <Button variant="outline" size="xs" class="w-6 p-0" data-slot="drp-nav" :aria-label="side === 'left' ? '开始日期上个月' : '结束日期上个月'" @click="shiftSide(side, -1)">‹</Button>
                    </ButtonGroup>
                    <Button variant="ghost" size="xs"
                      data-slot="drp-title"
                      class="drp-title-btn"
                      :class="{ active: ymOpen[side] }"
                      :aria-label="side === 'left' ? '快速跳转开始年月' : '快速跳转结束年月'"
                      @click="toggleYm(side)"
                    >
                      {{ visible[side].year }}年{{ pad2(visible[side].month) }}月
                    </Button>
                    <ButtonGroup :aria-label="side === 'left' ? '开始日期向后翻页' : '结束日期向后翻页'">
                      <Button variant="outline" size="xs" class="w-6 p-0" data-slot="drp-nav" :aria-label="side === 'left' ? '开始日期下个月' : '结束日期下个月'" @click="shiftSide(side, 1)">›</Button>
                      <Button variant="outline" size="xs" class="w-6 p-0" data-slot="drp-nav" :aria-label="side === 'left' ? '开始日期下一年' : '结束日期下一年'" @click="shiftSide(side, 12)">»</Button>
                    </ButtonGroup>
                  </div>

                  <div v-if="ymOpen[side]" class="drp-ym-panel" :aria-label="side === 'left' ? '选择开始年月' : '选择结束年月'">
                    <div class="drp-ym-years">
                      <Button variant="outline" size="xs"
                        v-for="year in yearOptions(side)"
                        :key="year"
                        type="button"
                        data-slot="drp-ym-year"
                        class="drp-ym-year p-0"
                        :class="{ active: year === ymYear[side] }"
                        @click="ymYear[side] = year"
                      >
                        {{ year }}
                      </Button>
                    </div>
                    <div class="drp-ym-grid">
                      <Button variant="outline" size="sm"
                        v-for="m in 12"
                        :key="m"
                        type="button"
                        data-slot="drp-ym-month"
                        class="drp-ym-btn p-0 text-xs"
                        :class="{ active: ymYear[side] === visible[side].year && m === visible[side].month }"
                        @click="selectMonth(side, m)"
                      >
                        {{ pad2(m) }}月
                      </Button>
                    </div>
                  </div>

                  <CalendarRoot v-else v-slot="{ grid, weekDays }" v-bind="reportCalendarOptions"
                    v-model:placeholder="visible[side]" :model-value="side === 'left' ? start : end"
                    :calendar-label="side === 'left' ? '开始日期' : '结束日期'"
                    @update:model-value="pickDay(side, $event)">
                    <CalendarGrid>
                      <CalendarGridHead>
                        <CalendarGridRow>
                          <CalendarHeadCell v-for="day in weekDays" :key="day" class="drp-wk">{{ day }}</CalendarHeadCell>
                        </CalendarGridRow>
                      </CalendarGridHead>
                      <CalendarGridBody>
                        <CalendarGridRow v-for="week in grid[0].rows" :key="week[0].toString()" class="mt-0.5">
                          <CalendarCell v-for="day in week" :key="day.toString()" :date="day" class="[&:has([data-selected])]:bg-transparent">
                            <CalendarCellTrigger :day="day" :month="grid[0].value" type="button"
                              data-slot="drp-day" class="drp-day w-full rounded-none p-0" :class="dayClasses(side, day)"
                              :data-iso="day.toString()" :aria-label="day.toString()">
                              <span class="drp-day-num">{{ day.day }}</span>
                            </CalendarCellTrigger>
                          </CalendarCell>
                        </CalendarGridRow>
                      </CalendarGridBody>
                    </CalendarGrid>
                  </CalendarRoot>
                </div>
              </div>
            </div>
          </div>

          <div class="drp-foot">
            <div class="drp-summary" :class="{ error: invalidOrder || overLimit }" aria-live="polite">
              <template v-if="invalidOrder">
                <span>结束日期不能早于开始日期</span>
                <Button variant="outline" size="xs" data-slot="drp-swap" class="ml-1.5 text-destructive" @click="swapDates">对调</Button>
              </template>
              <span v-else-if="overLimit">当前 {{ draftDays }} 天，超过单次查询上限 {{ maxDays }} 天</span>
              <span v-else-if="startInvalid || endInvalid">请输入有效的 YYYY-MM-DD 日期</span>
              <span v-else>已选 <strong>{{ draftStart }}</strong> 至 <strong>{{ draftEnd }}</strong> · 共 {{ draftDays }} 天</span>
            </div>
            <div class="drp-foot-btns">
              <Button variant="outline" size="xs" data-slot="drp-cancel" @click="closePanel()">取消</Button>
              <Button size="xs" data-slot="drp-apply" :disabled="applyDisabled" @click="applyPeriod()">应用</Button>
            </div>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  </div>
</template>

<style scoped>
.drp-wrap,
.drp-pop {
  --d-bg: light-dark(#ffffff, #141416);
  --d-card: light-dark(#ffffff, #1c1c1f);
  --d-tfoot: light-dark(#f9fafb, #222226);
  --d-hover: light-dark(rgb(15 23 42 / .035), rgb(255 255 255 / .05));
  --d-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --d-fg: light-dark(#111827, #f3f3f5);
  --d-fg-2: light-dark(#374151, #d4d4d8);
  --d-fg-3: light-dark(#525866, #9ca3af);
  --d-fg-4: light-dark(#6b7280, #71717a);
  --d-teal: light-dark(#0d9488, #2dd4bf);
  --d-teal-text: light-dark(#0f766e, #5eead4);
  --d-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .15));
  --d-err-text: light-dark(#be123c, #fda4af);
  font-variant-numeric: tabular-nums lining-nums;
}
.drp-wrap {
  position: relative;
}

.drp-trigger.is-open { border-color: var(--d-teal); box-shadow: 0 0 0 3px var(--d-teal-soft); }
.drp-ico { color: var(--d-fg-3); flex-shrink: 0; }
.drp-trigger.is-open .drp-ico { color: var(--d-teal-text); }
.drp-val { display: inline-flex; align-items: center; gap: 6px; letter-spacing: -0.005em; }
.drp-sep { color: var(--d-fg-4); font-size: 12px; }
.drp-chev { color: var(--d-fg-3); flex-shrink: 0; transition: transform .15s ease; }
.drp-trigger.is-open .drp-chev { transform: rotate(180deg); color: var(--d-fg-2); }

.drp-pop {
  display: flex;
  flex-direction: column;
  background: var(--d-card);
  font-family: var(--font-sans);
}
.drp-body { display: flex; }
.drp-presets {
  width: 112px;
  flex-shrink: 0;
  padding: 10px 8px;
  border-right: 1px solid var(--d-border);
  background: var(--d-tfoot);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.drp-preset-lbl { font-size: 12px; font-weight: 600; color: var(--d-fg-3); padding: 2px 8px 6px; }
.drp-cals { padding: 12px 14px 10px; display: flex; flex-direction: column; gap: 10px; }
.drp-inputs { display: flex; align-items: center; gap: 8px; padding-bottom: 10px; border-bottom: 1px solid var(--d-border); }
.drp-inputs-sep { color: var(--d-fg-3); font-size: 12px; flex-shrink: 0; }

.drp-panes { display: grid; grid-template-columns: repeat(2, 244px); }
.drp-pane { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.drp-pane:first-child { padding-right: 16px; }
.drp-pane + .drp-pane { padding-left: 16px; border-left: 1px solid var(--d-border); }
.drp-pane-role { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--d-fg-3); padding: 0 2px; }
.drp-pane-role strong { color: var(--d-fg-2); font-weight: 600; }
.drp-role-val { font-size: 12px; font-weight: 550; color: var(--d-teal-text); }

.drp-nav { display: flex; align-items: center; justify-content: space-between; gap: 4px; }
.drp-title-btn.active { background: var(--d-teal-soft); color: var(--d-teal-text); }
.drp-title-btn::after { content: '▾'; font-size: 12px; opacity: .55; line-height: 1; }

.drp-ym-panel { display: flex; flex-direction: column; gap: 8px; padding: 2px 0 4px; }
.drp-ym-years { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; }
.drp-ym-year, .drp-ym-btn { border-color: var(--d-border); background: var(--d-card); color: var(--d-fg-2); }
.drp-ym-year { height: 25px; font-weight: 550; }
.drp-ym-year.active { background: var(--d-fg); border-color: var(--d-fg); color: var(--d-bg); }
.drp-ym-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px; }
.drp-ym-btn:hover { background: var(--d-hover); color: var(--d-fg); border-color: var(--d-border-strong); }
.drp-ym-btn.active { background: var(--d-teal-soft); border-color: rgb(13 148 136 / .32); color: var(--d-teal-text); font-weight: 650; }

.drp-wk { height: 26px; display: grid; place-items: center; font-size: 12px; font-weight: 500; color: var(--d-fg-3); }
.drp-day {
  position: relative;
  height: 30px;
  background: transparent;
  color: var(--d-fg);
  font-size: 12.5px;
}
.drp-day.out { color: var(--d-fg-4); opacity: .45; }
.drp-day.in-range { background: var(--d-teal-soft); color: var(--d-teal-text); }
.drp-day.range-start { background: var(--d-teal-soft); border-radius: 7px 0 0 7px; }
.drp-day.range-end { background: var(--d-teal-soft); border-radius: 0 7px 7px 0; }
.drp-day-num { width: 28px; height: 28px; border-radius: 7px; display: grid; place-items: center; }
.drp-day:hover:not(.is-edge) .drp-day-num { background: var(--d-hover); color: var(--d-fg); }
.drp-day.is-edge .drp-day-num { background: var(--d-fg); color: var(--d-bg); font-weight: 650; }
.drp-day.is-today:not(.is-edge) .drp-day-num::after {
  content: '';
  position: absolute;
  bottom: 4px;
  left: 50%;
  transform: translateX(-50%);
  width: 4px;
  height: 4px;
  border-radius: 99px;
  background: var(--d-teal);
}

.drp-foot {
  padding: 9px 14px;
  border-top: 1px solid var(--d-border);
  background: var(--d-card);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.drp-summary { font-size: 12px; color: var(--d-fg-2); white-space: nowrap; display: inline-flex; align-items: center; }
.drp-summary strong { color: var(--d-fg); font-weight: 600; }
.drp-summary.error { color: var(--d-err-text); font-weight: 550; }
.drp-foot-btns { display: flex; align-items: center; gap: 6px; }
</style>
