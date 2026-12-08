<script setup lang="ts">
import type { WeldingDailyWaitRow } from '../api/generated/types.gen'
import { computed, shallowRef, watch } from 'vue'
import { getWeldingDailyWait } from '../api/welding'
import { formatChineseDate } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import { weldingDisplay } from '../utils/weldingReport'
import AppIcon from './AppIcon.vue'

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
  <article class="report-kpi-card" aria-label="每日等待时长" :aria-busy="loading"
    style="--kpi-color: rgb(var(--info-color)); --kpi-soft: rgb(var(--info-color) / .1)">
    <span class="report-kpi-card__icon"><AppIcon name="clock" size="22" tone="current" /></span>
    <span class="report-kpi-card__label welding-kpi-title">每日等待时长</span>
    <p class="welding-kpi-value" :class="{ 'report-kpi-card__duration': total === null }" :title="error || undefined" aria-live="polite">
      <template v-if="total !== null"><strong>{{ weldingDisplay(total, 'hours', 2) }}</strong><small>h</small></template>
      <strong v-else>{{ loading ? '读取中' : error ? '读取失败' : '待核实' }}</strong>
    </p>
    <p><small>{{ formatChineseDate(day) }} · {{ total === null ? '全部设备' : `${rows.length} 台合计` }} · 全部项目</small></p>
    <p v-if="cutoff"><small>累计截至 {{ cutoff }}</small></p>
  </article>
</template>

<style scoped>
.welding-kpi-value { display:flex; flex-wrap:wrap; align-items:baseline; gap:0 var(--space-1); }
</style>
