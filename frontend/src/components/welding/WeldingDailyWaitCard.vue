<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { computed } from 'vue'
import { getWeldingDailyWait } from '@/api/welding'
import { formatChineseDate } from '@/utils/dateDisplay'
import { weldingDisplay } from '@/utils/weldingReport'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'

const props = defineProps<{ lineId: string; day: string; devices: number[]; refresh: number; active: boolean }>()
const { data, isFetching: loading, error } = useQuery({
  queryKey: computed(() => ['welding', props.lineId, 'daily-wait', props.day, props.refresh]),
  staleTime: 10_000,
  enabled: () => props.active,
  queryFn: ({ signal }) => getWeldingDailyWait(props.lineId, props.day, signal),
}, queryClient)
const rows = computed(() => data.value?.rows ?? [])
const total = computed(() => {
  const byDevice = new Map(rows.value.map(row => [row.device_no, row.waiting_hours]))
  if (!byDevice.size || props.devices.some(device => !byDevice.has(device))) return null
  let hours = 0
  for (const value of byDevice.values()) {
    if (value === null) return null
    hours += value
  }
  return hours
})
const cutoff = computed(() => {
  if (total.value === null) return ''
  const times = rows.value.flatMap(row => row.data_as_of ? [row.data_as_of.slice(11, 19)] : []).sort()
  const first = times[0]
  const last = times.at(-1)
  return first === last ? first : `${first}–${last}`
})

</script>

<template>
  <HomeKpiCard variant="report" title="每日等待时长" icon="clock" color="rgb(var(--warning-color))"
    aria-label="每日等待时长" :aria-busy="loading" :value="total" unit="h" :precision="2">
    <template #value>
      <p class="metric-value" :class="{ 'metric-value--duration': total === null }" :title="error?.message" aria-live="polite">
        <template v-if="total !== null">{{ weldingDisplay(total, 'hours', 2) }} <small>h</small></template>
        <template v-else>{{ loading ? '读取中' : error ? '读取失败' : '待核实' }}</template>
      </p>
    </template>
    <template #footer>
      <div class="metric-note">
        {{ formatChineseDate(day) }} · {{ total === null ? '全部设备' : `${rows.length} 台合计` }} · 全部项目
        <div v-if="cutoff">累计截至 {{ cutoff }}</div>
      </div>
    </template>
  </HomeKpiCard>
</template>
