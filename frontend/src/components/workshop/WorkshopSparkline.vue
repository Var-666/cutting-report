<script setup lang="ts">
import { computed } from 'vue'
import MetricSparkline from '@/components/common/MetricSparkline.vue'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import type { WorkshopTrend } from '@/api/generated/types.gen'

const props = defineProps<{
  rows?: WorkshopTrend[] | null
  metric: Exclude<keyof WorkshopTrend, 'report_date'>
  label: string
  unit: string
}>()

const days = computed(() => props.rows?.slice(-12) ?? [])
const values = computed(() => days.value.map(day => day[props.metric]))
</script>

<template>
  <span v-if="days.length > 1">
    <TooltipProvider :delay-duration="100">
      <Tooltip>
        <TooltipTrigger as="span" tabindex="0" class="block size-full">
          <MetricSparkline class="size-full" variant="bar" :values="values" :max-points="days.length" :label="label" />
        </TooltipTrigger>
        <TooltipContent class="tabular-nums" side="bottom">
          <strong>{{ label }}</strong>
          <div v-for="day in days" :key="day.report_date" class="mt-1 flex justify-between gap-4">
            <span>{{ day.report_date }}</span>
            <span>{{ metric === 'confirmation_rate' ? day[metric].toFixed(1) : day[metric] }}{{ unit }}</span>
          </div>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  </span>
</template>
