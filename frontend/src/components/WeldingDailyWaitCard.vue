<script setup lang="ts">
import type { WeldingDailyWaitRow } from '../api/generated/types.gen'
import { computed, shallowRef, watch } from 'vue'
import { getWeldingDailyWait } from '../api/welding'
import { formatChineseDate } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import { weldingDisplay } from '../utils/weldingReport'
import HomeKpiCard from './HomeKpiCard.vue'

const props = defineProps<{ lineId: string; day: string; devices: number[]; refresh: number; active: boolean }>()
const rows = shallowRef<WeldingDailyWaitRow[]>([])
const loading = shallowRef(false)
const error = shallowRef('')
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

watch([() => props.lineId, () => props.day, () => props.refresh, () => props.active],
  async ([line, day, , active], previous, onCleanup) => {
    if (line !== previous[0] || day !== previous[1]) rows.value = []
    if (!active) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    loading.value = true
    error.value = ''
    try {
      const result = await getWeldingDailyWait(line, day, controller.signal)
      if (!controller.signal.aborted) rows.value = result.rows
    } catch (caught) {
      if (!controller.signal.aborted) {
        rows.value = []
        error.value = toError(caught).message
      }
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, { immediate: true })
</script>

<template>
  <HomeKpiCard variant="report" title="每日等待时长" icon="clock" color="rgb(var(--warning-color))"
    aria-label="每日等待时长" :aria-busy="loading" :value="total" unit="h" :precision="2">
    <template #value>
      <p class="metric-value" :class="{ 'metric-value--duration': total === null }" :title="error || undefined" aria-live="polite">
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
