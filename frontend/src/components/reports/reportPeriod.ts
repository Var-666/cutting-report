import { startOfMonth } from '@internationalized/date'
import type { DateValue } from 'reka-ui'
import { onDeactivated, ref, watch } from 'vue'
import type { Button } from '@/components/ui/button'

export const reportCalendarOptions = {
  locale: 'zh-CN',
  weekStartsOn: 1,
  weekdayFormat: 'narrow',
  fixedWeeks: true,
  preventDeselect: true,
} as const

export function inclusiveDays(start: DateValue, end: DateValue) {
  return end.calendar.toJulianDay(end) - start.calendar.toJulianDay(start) + 1
}

export function periodAnchors(end: DateValue) {
  const month = startOfMonth(end)
  return {
    month,
    quarter: month.set({ month: 1 + 3 * Math.floor((end.month - 1) / 3) }),
    previousMonth: month.subtract({ months: 1 }),
    previousMonthEnd: month.subtract({ days: 1 }),
  }
}

export function usePeriodPopover(props: { disabled: boolean }, resetDraft: () => void) {
  const trigger = ref<InstanceType<typeof Button> | null>(null)
  const open = ref(false)

  function setOpen(value: boolean) {
    if (value && props.disabled) return
    if (value) resetDraft()
    open.value = value
  }

  function closePanel() {
    open.value = false
    trigger.value?.$el.focus({ preventScroll: true })
  }

  watch(() => props.disabled, disabled => { if (disabled) setOpen(false) })
  onDeactivated(() => setOpen(false))
  return { trigger, open, setOpen, closePanel }
}
