<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { CalendarDays, ChevronDown } from '@lucide/vue'
import { reportToday } from '@/api/reportDates'
import { reportAsyncError } from '@/api/browserObservations'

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
interface DayCell {
  iso: string
  day: number
  out: boolean
  isMyEdge: boolean
  hasStartBand: boolean
  hasEndBand: boolean
  inRange: boolean
  isToday: boolean
}

const ISO_RE = /^\d{4}-\d{2}-\d{2}$/
const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']

const wrapEl = ref<HTMLElement | null>(null)
const triggerEl = ref<HTMLButtonElement | null>(null)
const popEl = ref<HTMLElement | null>(null)
const popStyle = ref<Record<string, string>>({})
const open = ref(false)
const draftStart = ref(props.startDate)
const draftEnd = ref(props.endDate)
const startInput = ref(props.startDate)
const endInput = ref(props.endDate)
const startInvalid = ref(false)
const endInvalid = ref(false)
const leftYear = ref(2026)
const leftMonth = ref(11)
const rightYear = ref(2026)
const rightMonth = ref(11)
const ymOpen = ref<{ left: boolean; right: boolean }>({ left: false, right: false })
const ymYear = ref<{ left: number; right: number }>({ left: 2026, right: 2026 })
const ymYearBase = ref<{ left: number; right: number }>({ left: 2026, right: 2026 })

function pad2(value: number) {
  return String(value).padStart(2, '0')
}

function toISO(date: Date) {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

function parseISO(value: string) {
  const [y, m, d] = value.split('-').map(Number)
  return new Date(y, m - 1, d)
}

function isValidISO(value: string) {
  if (!ISO_RE.test(value)) return false
  return toISO(parseISO(value)) === value
}

function addDays(iso: string, offset: number) {
  const date = parseISO(iso)
  date.setDate(date.getDate() + offset)
  return toISO(date)
}

function inclusiveDays(start: string, end: string) {
  return Math.round((parseISO(end).getTime() - parseISO(start).getTime()) / 86_400_000) + 1
}

const today = computed(() => props.anchorDate || reportToday())

const presets = computed(() => {
  const anchor = isValidISO(today.value) ? today.value : reportToday()
  const anchorDate = parseISO(anchor)
  const y = anchorDate.getFullYear()
  const m = anchorDate.getMonth()
  const prevMonthStart = new Date(y, m - 1, 1)
  const prevMonthEnd = new Date(y, m, 0)
  const quarterStartMonth = Math.floor(m / 3) * 3
  return [
    { id: 'today', label: '今天', start: anchor, end: anchor },
    { id: 'yesterday', label: '昨天', start: addDays(anchor, -1), end: addDays(anchor, -1) },
    { id: 'last7', label: '近 7 天', start: addDays(anchor, -6), end: anchor },
    { id: 'last30', label: '近 30 天', start: addDays(anchor, -29), end: anchor },
    { id: 'last90', label: '近 90 天', start: addDays(anchor, -89), end: anchor },
    { id: 'month', label: '本月至今', start: `${y}-${pad2(m + 1)}-01`, end: anchor },
    { id: 'previous_month', label: '上月完整', start: toISO(prevMonthStart), end: toISO(prevMonthEnd) },
    { id: 'quarter', label: '本季度至今', start: `${y}-${pad2(quarterStartMonth + 1)}-01`, end: anchor },
    { id: 'ytd', label: '今年至今', start: `${y}-01-01`, end: anchor },
  ].filter(item => inclusiveDays(item.start, item.end) <= props.maxDays)
})

const invalidOrder = computed(() => isValidISO(draftStart.value) && isValidISO(draftEnd.value) && draftStart.value > draftEnd.value)
const draftDays = computed(() => (invalidOrder.value || !isValidISO(draftStart.value) || !isValidISO(draftEnd.value))
  ? 0 : inclusiveDays(draftStart.value, draftEnd.value))
const overLimit = computed(() => !invalidOrder.value && draftDays.value > props.maxDays)
const applyDisabled = computed(() => invalidOrder.value || overLimit.value || startInvalid.value || endInvalid.value)
const sameMonth = computed(() => leftYear.value === rightYear.value && leftMonth.value === rightMonth.value)
const showBand = computed(() => !invalidOrder.value && !sameMonth.value)

function yearOptions(side: Side) {
  const base = ymYearBase.value[side]
  return [base - 2, base - 1, base, base + 1]
}

function focusSide(side: Side, iso: string) {
  if (!isValidISO(iso)) return
  const date = parseISO(iso)
  if (side === 'left') {
    leftYear.value = date.getFullYear()
    leftMonth.value = date.getMonth()
  } else {
    rightYear.value = date.getFullYear()
    rightMonth.value = date.getMonth()
  }
}

function buildGrid(side: Side): DayCell[] {
  const year = side === 'left' ? leftYear.value : rightYear.value
  const month = side === 'left' ? leftMonth.value : rightMonth.value
  const first = new Date(year, month, 1)
  const offset = (first.getDay() + 6) % 7
  const startDt = new Date(year, month, 1 - offset)
  const cells: DayCell[] = []
  for (let i = 0; i < 42; i++) {
    const dt = new Date(startDt.getFullYear(), startDt.getMonth(), startDt.getDate() + i)
    const iso = toISO(dt)
    const out = dt.getMonth() !== month
    const isMyEdge = !out && ((side === 'left' && iso === draftStart.value) || (side === 'right' && iso === draftEnd.value))
    cells.push({
      iso,
      day: dt.getDate(),
      out,
      isMyEdge,
      hasStartBand: showBand.value && isMyEdge && side === 'left' && iso < draftEnd.value,
      hasEndBand: showBand.value && isMyEdge && side === 'right' && iso > draftStart.value,
      inRange: showBand.value && !out && iso > draftStart.value && iso < draftEnd.value,
      isToday: !out && iso === today.value,
    })
  }
  return cells
}

const leftCells = computed(() => buildGrid('left'))
const rightCells = computed(() => buildGrid('right'))

function shiftSide(side: Side, delta: number) {
  ymOpen.value = { ...ymOpen.value, [side]: false }
  if (side === 'left') {
    const next = new Date(leftYear.value, leftMonth.value + delta, 1)
    leftYear.value = next.getFullYear()
    leftMonth.value = next.getMonth()
  } else {
    const next = new Date(rightYear.value, rightMonth.value + delta, 1)
    rightYear.value = next.getFullYear()
    rightMonth.value = next.getMonth()
  }
}

function toggleYm(side: Side) {
  const nextOpen = !ymOpen.value[side]
  const currentYear = side === 'left' ? leftYear.value : rightYear.value
  ymOpen.value = { ...ymOpen.value, [side]: nextOpen }
  ymYear.value = { ...ymYear.value, [side]: currentYear }
  if (nextOpen) ymYearBase.value = { ...ymYearBase.value, [side]: currentYear }
}

function selectYear(side: Side, year: number) {
  ymYear.value = { ...ymYear.value, [side]: year }
}

function selectMonth(side: Side, month: number) {
  if (side === 'left') {
    leftYear.value = ymYear.value.left
    leftMonth.value = month
  } else {
    rightYear.value = ymYear.value.right
    rightMonth.value = month
  }
  ymOpen.value = { ...ymOpen.value, [side]: false }
}

function pickDay(side: Side, cell: DayCell) {
  if (side === 'left') {
    draftStart.value = cell.iso
    startInput.value = cell.iso
    startInvalid.value = false
    if (cell.out) focusSide('left', cell.iso)
  } else {
    draftEnd.value = cell.iso
    endInput.value = cell.iso
    endInvalid.value = false
    if (cell.out) focusSide('right', cell.iso)
  }
}

function commitManual(side: 'start' | 'end') {
  const raw = (side === 'start' ? startInput.value : endInput.value).trim()
  if (!isValidISO(raw)) {
    if (side === 'start') startInvalid.value = true
    else endInvalid.value = true
    return
  }
  if (side === 'start') {
    startInvalid.value = false
    draftStart.value = raw
    startInput.value = raw
    focusSide('left', raw)
    ymOpen.value = { ...ymOpen.value, left: false }
  } else {
    endInvalid.value = false
    draftEnd.value = raw
    endInput.value = raw
    focusSide('right', raw)
    ymOpen.value = { ...ymOpen.value, right: false }
  }
}

function selectPreset(start: string, end: string) {
  draftStart.value = start
  draftEnd.value = end
  startInput.value = start
  endInput.value = end
  startInvalid.value = false
  endInvalid.value = false
  ymOpen.value = { left: false, right: false }
  focusSide('left', start)
  focusSide('right', end)
}

function swapDates() {
  const nextStart = draftEnd.value
  const nextEnd = draftStart.value
  draftStart.value = nextStart
  draftEnd.value = nextEnd
  startInput.value = nextStart
  endInput.value = nextEnd
  startInvalid.value = false
  endInvalid.value = false
  focusSide('left', nextStart)
  focusSide('right', nextEnd)
}

function isPresetActive(start: string, end: string) {
  return draftStart.value === start && draftEnd.value === end
}

function openPicker() {
  if (props.disabled) return
  draftStart.value = props.startDate
  draftEnd.value = props.endDate
  startInput.value = props.startDate
  endInput.value = props.endDate
  startInvalid.value = false
  endInvalid.value = false
  ymOpen.value = { left: false, right: false }
  focusSide('left', props.startDate)
  focusSide('right', props.endDate)
  open.value = true
}

function closePicker(commit: boolean, returnFocus = false) {
  if (commit) {
    commitManual('start')
    commitManual('end')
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
    const matched = presets.value.find(item => item.start === draftStart.value && item.end === draftEnd.value)
    emit('update:startDate', draftStart.value)
    emit('update:endDate', draftEnd.value)
    emit('validation-error', '')
    emit('apply', { startDate: draftStart.value, endDate: draftEnd.value, preset: matched?.id || 'custom' })
  }
  open.value = false
  ymOpen.value = { left: false, right: false }
  if (returnFocus) triggerEl.value?.focus({ preventScroll: true })
}

function updatePopPosition() {
  if (!open.value || !triggerEl.value || !popEl.value) return
  const pad = 12
  const tr = triggerEl.value.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  if (tr.width === 0 && tr.height === 0) return
  if (tr.bottom < 0 || tr.top > vh || tr.right < 0 || tr.left > vw) {
    closePicker(false)
    return
  }
  const pr = popEl.value.getBoundingClientRect()
  const width = pr.width || 660
  const height = pr.height || 360
  const rawLeft = props.align === 'left' ? tr.left : tr.right - width
  const left = Math.min(Math.max(rawLeft, pad), Math.max(pad, vw - width - pad))
  const below = tr.bottom + 6
  const above = tr.top - height - 6
  const top = (below + height > vh - pad && above >= pad)
    ? above
    : Math.min(Math.max(below, pad), Math.max(pad, vh - height - pad))
  popStyle.value = { top: `${Math.round(top)}px`, left: `${Math.round(left)}px` }
}

function handleDocumentClick(event: MouseEvent) {
  if (!open.value) return
  const target = event.target as Node
  if (wrapEl.value?.contains(target) || popEl.value?.contains(target)) return
  closePicker(false)
}

function handleKeydown(event: KeyboardEvent) {
  if (open.value && event.key === 'Escape') closePicker(false, true)
}

watch(open, isOpen => {
  if (isOpen) {
    document.addEventListener('click', handleDocumentClick)
    document.addEventListener('keydown', handleKeydown)
    window.addEventListener('resize', updatePopPosition)
    document.addEventListener('scroll', updatePopPosition, true)
    nextTick(updatePopPosition).catch(reportAsyncError)
  } else {
    document.removeEventListener('click', handleDocumentClick)
    document.removeEventListener('keydown', handleKeydown)
    window.removeEventListener('resize', updatePopPosition)
    document.removeEventListener('scroll', updatePopPosition, true)
  }
})
watch(ymOpen, () => { if (open.value) nextTick(updatePopPosition).catch(reportAsyncError) })
watch(() => props.disabled, disabled => { if (disabled && open.value) closePicker(false) })
onDeactivated(() => closePicker(false))
onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
  document.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('resize', updatePopPosition)
  document.removeEventListener('scroll', updatePopPosition, true)
})
</script>

<template>
  <div ref="wrapEl" class="drp-wrap">
    <button
      ref="triggerEl"
      type="button"
      data-slot="drp-trigger"
      class="drp-trigger"
      :class="{ 'is-open': open }"
      :disabled="disabled"
      :aria-expanded="open"
      aria-haspopup="dialog"
      aria-label="选择报表统计区间"
      @click.stop="open ? closePicker(false) : openPicker()"
    >
      <CalendarDays :size="14" class="drp-ico" />
      <span class="drp-val">
        <span>{{ startDate }}</span>
        <span class="drp-sep">至</span>
        <span>{{ endDate }}</span>
      </span>
      <ChevronDown :size="13" class="drp-chev" />
    </button>

    <Teleport to="body">
      <div v-if="open" ref="popEl" class="drp-pop" :style="popStyle" role="dialog" aria-label="日期区间选择" @click.stop>
      <div class="drp-body">
        <div class="drp-presets" role="group" aria-label="快捷区间">
          <div class="drp-preset-lbl">快捷区间</div>
          <button
            v-for="item in presets"
            :key="item.id"
            type="button"
            data-slot="drp-preset"
            class="drp-preset"
            :class="{ active: isPresetActive(item.start, item.end) }"
            @click="selectPreset(item.start, item.end)"
          >
            {{ item.label }}
          </button>
        </div>

        <div class="drp-cals">
          <div class="drp-inputs">
            <label class="drp-input-box" :class="{ invalid: startInvalid || invalidOrder }">
              <span class="drp-input-lbl">开始</span>
              <input
                v-model="startInput"
                type="text"
                maxlength="10"
                placeholder="YYYY-MM-DD"
                aria-label="开始日期输入"
                @blur="commitManual('start')"
                @keydown.enter.prevent="commitManual('start')"
              />
            </label>
            <span class="drp-inputs-sep">至</span>
            <label class="drp-input-box" :class="{ invalid: endInvalid || invalidOrder }">
              <span class="drp-input-lbl">结束</span>
              <input
                v-model="endInput"
                type="text"
                maxlength="10"
                placeholder="YYYY-MM-DD"
                aria-label="结束日期输入"
                @blur="commitManual('end')"
                @keydown.enter.prevent="commitManual('end')"
              />
            </label>
          </div>

          <div class="drp-panes">
            <div v-for="side in (['left', 'right'] as const)" :key="side" class="drp-pane">
              <div class="drp-pane-role">
                <strong>{{ side === 'left' ? '开始日期' : '结束日期' }}</strong>
                <span class="drp-role-val">{{ side === 'left' ? draftStart : draftEnd }}</span>
              </div>
              <div class="drp-nav">
                <div class="drp-nav-grp">
                  <button type="button" data-slot="drp-nav" class="drp-nav-btn" :aria-label="side === 'left' ? '开始日期上一年' : '结束日期上一年'" @click="shiftSide(side, -12)">«</button>
                  <button type="button" data-slot="drp-nav" class="drp-nav-btn" :aria-label="side === 'left' ? '开始日期上个月' : '结束日期上个月'" @click="shiftSide(side, -1)">‹</button>
                </div>
                <button
                  type="button"
                  data-slot="drp-title"
                  class="drp-title-btn"
                  :class="{ active: ymOpen[side] }"
                  :aria-label="side === 'left' ? '快速跳转开始年月' : '快速跳转结束年月'"
                  @click="toggleYm(side)"
                >
                  {{ side === 'left' ? `${leftYear}年${pad2(leftMonth + 1)}月` : `${rightYear}年${pad2(rightMonth + 1)}月` }}
                </button>
                <div class="drp-nav-grp">
                  <button type="button" data-slot="drp-nav" class="drp-nav-btn" :aria-label="side === 'left' ? '开始日期下个月' : '结束日期下个月'" @click="shiftSide(side, 1)">›</button>
                  <button type="button" data-slot="drp-nav" class="drp-nav-btn" :aria-label="side === 'left' ? '开始日期下一年' : '结束日期下一年'" @click="shiftSide(side, 12)">»</button>
                </div>
              </div>

              <div v-if="ymOpen[side]" class="drp-ym-panel" :aria-label="side === 'left' ? '选择开始年月' : '选择结束年月'">
                <div class="drp-ym-years">
                  <button
                    v-for="year in yearOptions(side)"
                    :key="year"
                    type="button"
                    data-slot="drp-ym-year"
                    class="drp-ym-year"
                    :class="{ active: year === ymYear[side] }"
                    @click="selectYear(side, year)"
                  >
                    {{ year }}
                  </button>
                </div>
                <div class="drp-ym-grid">
                  <button
                    v-for="m in 12"
                    :key="m"
                    type="button"
                    data-slot="drp-ym-month"
                    class="drp-ym-btn"
                    :class="{ active: ymYear[side] === (side === 'left' ? leftYear : rightYear) && m - 1 === (side === 'left' ? leftMonth : rightMonth) }"
                    @click="selectMonth(side, m - 1)"
                  >
                    {{ pad2(m) }}月
                  </button>
                </div>
              </div>

              <div v-else class="drp-grid">
                <div v-for="wk in WEEKDAYS" :key="wk" class="drp-wk">{{ wk }}</div>
                <button
                  v-for="cell in (side === 'left' ? leftCells : rightCells)"
                  :key="cell.iso"
                  type="button"
                  data-slot="drp-day"
                  class="drp-day"
                  :class="{
                    out: cell.out,
                    'range-start': cell.hasStartBand,
                    'range-end': cell.hasEndBand,
                    'is-edge': cell.isMyEdge,
                    'in-range': cell.inRange,
                    'is-today': cell.isToday,
                  }"
                  :data-iso="cell.iso"
                  :aria-label="cell.iso"
                  @click="pickDay(side, cell)"
                >
                  <span class="drp-day-num">{{ cell.day }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="drp-foot">
        <div class="drp-summary" :class="{ error: invalidOrder || overLimit }" aria-live="polite">
          <template v-if="invalidOrder">
            <span>结束日期不能早于开始日期</span>
            <button type="button" data-slot="drp-swap" class="drp-swap" @click="swapDates">对调</button>
          </template>
          <span v-else-if="overLimit">当前 {{ draftDays }} 天，超过单次查询上限 {{ maxDays }} 天</span>
          <span v-else-if="startInvalid || endInvalid">请输入有效的 YYYY-MM-DD 日期</span>
          <span v-else>已选 <strong>{{ draftStart }}</strong> 至 <strong>{{ draftEnd }}</strong> · 共 {{ draftDays }} 天</span>
        </div>
        <div class="drp-foot-btns">
          <button type="button" data-slot="drp-cancel" class="drp-action-btn" @click="closePicker(false, true)">取消</button>
          <button type="button" data-slot="drp-apply" class="drp-action-btn is-primary" :disabled="applyDisabled" @click="closePicker(true, true)">应用</button>
        </div>
      </div>
    </div>
    </Teleport>
  </div>
</template>

<style scoped>
.drp-wrap,
.drp-pop {
  --d-bg: light-dark(#ffffff, #141416);
  --d-card: light-dark(#ffffff, #1c1c1f);
  --d-tfoot: light-dark(#f9fafb, #222226);
  --d-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --d-hover: light-dark(rgb(15 23 42 / .035), rgb(255 255 255 / .05));
  --d-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --d-border-strong: light-dark(rgb(15 23 42 / .15), rgb(255 255 255 / .16));
  --d-fg: light-dark(#111827, #f3f3f5);
  --d-fg-2: light-dark(#374151, #d4d4d8);
  --d-fg-3: light-dark(#525866, #9ca3af);
  --d-fg-4: light-dark(#6b7280, #71717a);
  --d-teal: light-dark(#0d9488, #2dd4bf);
  --d-teal-text: light-dark(#0f766e, #5eead4);
  --d-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .15));
  --d-err: light-dark(#e11d48, #fb7185);
  --d-err-text: light-dark(#be123c, #fda4af);
  --d-err-soft: light-dark(rgb(225 29 72 / .09), rgb(251 113 133 / .14));
  --d-shadow-sm: light-dark(0 1px 2px rgb(15 23 42 / .025), 0 1px 2px rgb(0 0 0 / .26));
  --d-shadow-pop: light-dark(0 16px 40px rgb(15 23 42 / .11), 0 20px 48px rgb(0 0 0 / .56));
  font-variant-numeric: tabular-nums lining-nums;
}
.drp-wrap {
  position: relative;
}

.drp-trigger {
  appearance: none;
  height: 32px;
  padding: 0 10px 0 9px;
  border-radius: 8px;
  background: var(--d-card);
  border: 1px solid var(--d-border-strong);
  color: var(--d-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  cursor: pointer;
  white-space: nowrap;
  box-shadow: var(--d-shadow-sm);
  transition: border-color .14s ease, box-shadow .14s ease, background .14s ease;
}
.drp-trigger:hover:not(:disabled) { background: var(--d-hover); }
.drp-trigger.is-open { border-color: var(--d-teal); box-shadow: 0 0 0 3px var(--d-teal-soft); }
.drp-trigger:disabled { opacity: .5; cursor: not-allowed; }
.drp-ico { color: var(--d-fg-3); flex-shrink: 0; }
.drp-trigger.is-open .drp-ico { color: var(--d-teal-text); }
.drp-val { display: inline-flex; align-items: center; gap: 6px; letter-spacing: -0.005em; }
.drp-sep { color: var(--d-fg-4); font-size: 12px; }
.drp-chev { color: var(--d-fg-3); flex-shrink: 0; transition: transform .15s ease; }
.drp-trigger.is-open .drp-chev { transform: rotate(180deg); color: var(--d-fg-2); }

.drp-pop {
  position: fixed;
  top: 0;
  left: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  max-width: calc(100vw - 24px);
  max-height: calc(100vh - 24px);
  background: var(--d-card);
  border: 1px solid var(--d-border-strong);
  border-radius: 12px;
  box-shadow: var(--d-shadow-pop);
  overflow: auto;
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
.drp-preset {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--d-fg-2);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  height: 28px;
  padding: 0 9px;
  border-radius: 6px;
  text-align: left;
  cursor: pointer;
  white-space: nowrap;
}
.drp-preset:hover { background: var(--d-hover); color: var(--d-fg); }
.drp-preset.active { background: var(--d-teal-soft); color: var(--d-teal-text); font-weight: 600; }

.drp-cals { padding: 12px 14px 10px; display: flex; flex-direction: column; gap: 10px; }
.drp-inputs { display: flex; align-items: center; gap: 8px; padding-bottom: 10px; border-bottom: 1px solid var(--d-border); }
.drp-input-box {
  flex: 1;
  height: 29px;
  padding: 0 9px;
  border-radius: 7px;
  border: 1px solid var(--d-border-strong);
  background: var(--d-bg);
  display: flex;
  align-items: center;
  gap: 6px;
}
.drp-input-box:focus-within { border-color: var(--d-teal); box-shadow: 0 0 0 2.5px var(--d-teal-soft); }
.drp-input-box.invalid { border-color: var(--d-err); box-shadow: 0 0 0 2.5px var(--d-err-soft); }
.drp-input-lbl { font-size: 12px; color: var(--d-fg-3); white-space: nowrap; }
.drp-input-box input {
  width: 100%;
  min-width: 0;
  height: 100%;
  padding: 0;
  border: 0;
  border-radius: 0;
  outline: 0;
  background: transparent;
  color: var(--d-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
}
.drp-inputs-sep { color: var(--d-fg-3); font-size: 12px; flex-shrink: 0; }

.drp-panes { display: grid; grid-template-columns: repeat(2, 244px); }
.drp-pane { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.drp-pane:first-child { padding-right: 16px; }
.drp-pane + .drp-pane { padding-left: 16px; border-left: 1px solid var(--d-border); }
.drp-pane-role { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--d-fg-3); padding: 0 2px; }
.drp-pane-role strong { color: var(--d-fg-2); font-weight: 600; }
.drp-role-val { font-size: 12px; font-weight: 550; color: var(--d-teal-text); }

.drp-nav { display: flex; align-items: center; justify-content: space-between; gap: 4px; }
.drp-nav-grp { display: inline-flex; align-items: center; gap: 2px; }
.drp-nav-btn {
  appearance: none;
  width: 24px;
  height: 24px;
  border-radius: 6px;
  border: 1px solid var(--d-border);
  background: var(--d-card);
  color: var(--d-fg-2);
  display: grid;
  place-items: center;
  cursor: pointer;
  font-size: 13px;
  line-height: 1;
}
.drp-nav-btn:hover { background: var(--d-hover); color: var(--d-fg); border-color: var(--d-border-strong); }
.drp-title-btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--d-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 650;
  height: 24px;
  padding: 0 6px;
  border-radius: 6px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  white-space: nowrap;
}
.drp-title-btn:hover { background: var(--d-slot); color: var(--d-teal-text); }
.drp-title-btn.active { background: var(--d-teal-soft); color: var(--d-teal-text); }
.drp-title-btn::after { content: '▾'; font-size: 12px; opacity: .55; line-height: 1; }

.drp-ym-panel { display: flex; flex-direction: column; gap: 8px; padding: 2px 0 4px; }
.drp-ym-years { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; }
.drp-ym-year {
  appearance: none;
  border: 1px solid var(--d-border);
  background: var(--d-card);
  color: var(--d-fg-2);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  height: 25px;
  border-radius: 6px;
  cursor: pointer;
}
.drp-ym-year.active { background: var(--d-fg); border-color: var(--d-fg); color: var(--d-bg); }
.drp-ym-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px; }
.drp-ym-btn {
  appearance: none;
  border: 1px solid var(--d-border);
  background: var(--d-card);
  color: var(--d-fg-2);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  height: 32px;
  border-radius: 7px;
  cursor: pointer;
}
.drp-ym-btn:hover { background: var(--d-hover); color: var(--d-fg); border-color: var(--d-border-strong); }
.drp-ym-btn.active { background: var(--d-teal-soft); border-color: rgb(13 148 136 / .32); color: var(--d-teal-text); font-weight: 650; }

.drp-grid { display: grid; grid-template-columns: repeat(7, 1fr); row-gap: 2px; }
.drp-wk { height: 26px; display: grid; place-items: center; font-size: 12px; font-weight: 500; color: var(--d-fg-3); }
.drp-day {
  position: relative;
  height: 30px;
  border: 0;
  background: transparent;
  color: var(--d-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  padding: 0;
  display: grid;
  place-items: center;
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
.drp-swap {
  appearance: none;
  border: 1px solid rgb(225 29 72 / .28);
  background: var(--d-err-soft);
  color: var(--d-err-text);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  height: 22px;
  padding: 0 7px;
  border-radius: 5px;
  margin-left: 6px;
  cursor: pointer;
}
.drp-foot-btns { display: flex; align-items: center; gap: 6px; }
.drp-action-btn {
  appearance: none;
  height: 26px;
  padding: 0 10px;
  border-radius: 7px;
  border: 1px solid var(--d-border-strong);
  background: var(--d-card);
  color: var(--d-fg);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
}
.drp-action-btn:hover:not(:disabled) { background: var(--d-hover); }
.drp-action-btn.is-primary { background: var(--d-fg); border-color: var(--d-fg); color: var(--d-bg); }
.drp-action-btn.is-primary:hover:not(:disabled) { opacity: .88; }
.drp-action-btn:disabled { opacity: .45; cursor: not-allowed; }
</style>
