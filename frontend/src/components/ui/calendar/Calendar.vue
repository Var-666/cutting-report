<script lang="ts" setup>
import type { CalendarRootEmits, CalendarRootProps, DateValue } from "reka-ui"
import type { HTMLAttributes, Ref } from "vue"
import type { LayoutTypes } from "."
import { getLocalTimeZone, today } from "@internationalized/date"
import { createReusableTemplate, reactiveOmit, useVModel } from "@vueuse/core"
import { cn } from "@/lib/utils"
import { CalendarRoot, useDateFormatter, useForwardPropsEmits, useLocale } from "reka-ui"
import { createYear, createYearRange, toDate } from "reka-ui/date"
import { computed, toRaw, toRef, watch } from "vue"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { CalendarCell, CalendarCellTrigger, CalendarGrid, CalendarGridBody, CalendarGridHead, CalendarGridRow, CalendarHeadCell, CalendarHeader, CalendarHeading, CalendarNextButton, CalendarPrevButton } from "."

const props = withDefaults(defineProps<CalendarRootProps & { class?: HTMLAttributes["class"], layout?: LayoutTypes, yearRange?: DateValue[] }>(), {
  modelValue: undefined,
  layout: undefined,
})
const emits = defineEmits<CalendarRootEmits>()

const delegatedProps = reactiveOmit(props, "class", "layout", "placeholder")

const placeholder = useVModel(props, "placeholder", emits, {
  passive: true,
  defaultValue: props.defaultPlaceholder ?? today(getLocalTimeZone()),
}) as Ref<DateValue>

const locale = useLocale(toRef(() => props.locale))
const formatter = useDateFormatter(locale.value)
watch(locale, value => formatter.setLocale(value))

const yearRange = computed(() => {
  return props.yearRange ?? createYearRange({
    start: props.minValue ?? (toRaw(props.placeholder) ?? props.defaultPlaceholder ?? today(getLocalTimeZone()))
      .cycle("year", -100),

    end: props.maxValue ?? (toRaw(props.placeholder) ?? props.defaultPlaceholder ?? today(getLocalTimeZone()))
      .cycle("year", 10),
  })
})

const [DefineMonthTemplate, ReuseMonthTemplate] = createReusableTemplate<{ date: DateValue }>()
const [DefineYearTemplate, ReuseYearTemplate] = createReusableTemplate<{ date: DateValue }>()

const triggerClass = "gap-1 border-transparent px-2.5 font-medium tabular-nums shadow-none hover:bg-muted data-[state=open]:bg-primary/10 data-[state=open]:text-primary focus-visible:ring-2"
const menuClass = "min-w-28 rounded-lg shadow-lg [&_[data-reka-select-viewport]]:max-h-42"
const itemClass = "cursor-pointer rounded-md tabular-nums motion-safe:transition-colors motion-safe:duration-100 data-[state=checked]:bg-primary/10 data-[state=checked]:font-medium data-[state=checked]:text-primary"

const forwarded = useForwardPropsEmits(delegatedProps, emits)
</script>

<template>
  <DefineMonthTemplate v-slot="{ date }">
    <Select :model-value="date.month" @update:model-value="value => placeholder = placeholder.set({ month: Number(value) })">
      <SelectTrigger aria-label="月份" size="sm" :class="cn(triggerClass, 'w-20')">
        <SelectValue />
      </SelectTrigger>
      <SelectContent scroll-on-click :class="menuClass" align="center">
        <SelectItem v-for="month in createYear({ dateObj: date })" :key="month.toString()" :value="month.month" :class="itemClass">
          {{ formatter.custom(toDate(month), { month: 'short', calendar: month.calendar.identifier }) }}
        </SelectItem>
      </SelectContent>
    </Select>
  </DefineMonthTemplate>

  <DefineYearTemplate v-slot="{ date }">
    <Select :model-value="date.year" @update:model-value="value => placeholder = placeholder.set({ year: Number(value) })">
      <SelectTrigger aria-label="年份" size="sm" :class="cn(triggerClass, 'w-24')">
        <SelectValue />
      </SelectTrigger>
      <SelectContent scroll-on-click :class="menuClass" align="center">
        <SelectItem v-for="year in yearRange" :key="year.toString()" :value="year.year" :class="itemClass">
          {{ formatter.custom(toDate(year), { year: 'numeric', calendar: year.calendar.identifier }) }}
        </SelectItem>
      </SelectContent>
    </Select>
  </DefineYearTemplate>

  <CalendarRoot
    v-slot="{ grid, weekDays, date }"
    v-bind="forwarded"
    v-model:placeholder="placeholder"
    data-slot="calendar"
    :class="cn('p-3', props.class)"
  >
    <CalendarHeader class="pt-0">
      <slot name="calendar-heading" :date="date" :month="ReuseMonthTemplate" :year="ReuseYearTemplate">
        <template v-if="layout === 'month-and-year'">
          <div class="flex items-center justify-center gap-2">
            <ReuseYearTemplate :date="date" />
            <ReuseMonthTemplate :date="date" />
          </div>
        </template>
        <template v-else-if="layout === 'month-only'">
          <div class="flex items-center justify-center gap-1">
            <ReuseMonthTemplate :date="date" />
            {{ formatter.custom(toDate(date), { year: 'numeric', calendar: date.calendar.identifier }) }}
          </div>
        </template>
        <template v-else-if="layout === 'year-only'">
          <div class="flex items-center justify-center gap-1">
            {{ formatter.custom(toDate(date), { month: 'short', calendar: date.calendar.identifier }) }}
            <ReuseYearTemplate :date="date" />
          </div>
        </template>
        <template v-else>
          <CalendarHeading />
        </template>
      </slot>

      <nav class="pointer-events-none flex items-center gap-1 absolute inset-0 justify-between">
        <CalendarPrevButton aria-label="上个月">
          <slot name="calendar-prev-icon" />
        </CalendarPrevButton>
        <CalendarNextButton aria-label="下个月">
          <slot name="calendar-next-icon" />
        </CalendarNextButton>
      </nav>
    </CalendarHeader>

    <div class="flex flex-col gap-y-4 mt-3 sm:flex-row sm:gap-x-4 sm:gap-y-0">
      <CalendarGrid v-for="month in grid" :key="month.value.toString()">
        <CalendarGridHead>
          <CalendarGridRow class="gap-1 border-b pb-2">
            <CalendarHeadCell
              v-for="day in weekDays" :key="day"
            >
              {{ day }}
            </CalendarHeadCell>
          </CalendarGridRow>
        </CalendarGridHead>
        <CalendarGridBody>
          <CalendarGridRow v-for="(weekDates, index) in month.rows" :key="`weekDate-${index}`" class="mt-1 w-full gap-1">
            <CalendarCell
              v-for="weekDate in weekDates"
              :key="weekDate.toString()"
              :date="weekDate"
            >
              <CalendarCellTrigger
                :day="weekDate"
                :month="month.value"
              />
            </CalendarCell>
          </CalendarGridRow>
        </CalendarGridBody>
      </CalendarGrid>
    </div>
  </CalendarRoot>
</template>
