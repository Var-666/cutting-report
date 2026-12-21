<script setup lang="ts">
import { computed } from 'vue'
import type { WeldingDailyWait } from '@/api/generated/types.gen'
import { weldingDailyWaitSource } from '@/api/welding'
import { useReportSeries } from '@/composables/useReportSeries'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import { formatChineseDate } from '@/utils/dateDisplay'
import { weldingDisplay } from '@/utils/weldingReport'
import { Timer } from '@lucide/vue'

const props = defineProps<{ lineId: string; day: string; devices: number[]; refresh: number; active: boolean }>()
const { data, loading, error } = useReportSeries<WeldingDailyWait>(
  () => weldingDailyWaitSource(props.lineId, props.day), () => props.refresh, () => props.active)
const status = computed(() => data.value?.meta?.report_data)
const busy = computed(() => loading.value || Boolean(!error.value && status.value?.refreshing))
const devices = computed(() => {
  if (!data.value) return []
  const byDevice = new Map(data.value.rows.map(row => [row.device_no, row]))
  const numbers = new Set([...props.devices, ...byDevice.keys()])
  return [...numbers].sort((a, b) => a - b).map(number => {
    const row = byDevice.get(number)
    return { number, hours: row?.waiting_hours ?? null, cutoff: row?.data_as_of?.slice(11, 19) }
  })
})
</script>

<template>
  <article class="wait-card rounded-xl border bg-card" aria-label="每日等待时长" :aria-busy="busy">
    <header class="flex flex-wrap items-center justify-between gap-1 text-xs">
      <span class="flex items-center gap-2 font-medium text-[var(--text-color-2)]">
        <Timer class="size-[18px] text-amber-600 dark:text-amber-400" aria-hidden="true" />每日等待时长
      </span>
      <span class="text-muted-foreground">{{ formatChineseDate(day) }} · 全部项目</span>
    </header>
    <div v-if="devices.length" class="wait-devices" :title="error || undefined" aria-live="polite">
      <div v-for="device in devices" :key="device.number" role="group" :aria-label="`设备 ${device.number}`" class="wait-device">
        <span>设备 {{ device.number }}</span>
        <span class="text-muted-foreground">{{ device.cutoff ? `截至 ${device.cutoff}` : '' }}</span>
        <strong v-if="device.hours !== null">{{ weldingDisplay(device.hours, 'hours', 2) }} <small>h</small></strong>
        <span v-else class="text-amber-700 dark:text-amber-300">待核实</span>
      </div>
    </div>
    <p v-else class="text-sm" :title="error || undefined" aria-live="polite">
      {{ loading ? '读取中' : error ? '读取失败' : '待核实' }}
    </p>
    <span v-if="error && devices.length" role="status">刷新失败，显示上次数据</span>
    <span v-else-if="busy && data && !status?.refresh_failed" role="status">正在更新，显示上次数据</span>
    <ReportDataStatus v-else-if="!error" status-only :meta="data?.meta" />
  </article>
</template>

<style scoped>
.wait-card { min-width:0; display:grid; align-content:center; gap:var(--space-2); padding:var(--space-3) var(--space-4); font-size:var(--font-auxiliary); }
.wait-devices { max-height:112px; overflow:auto; font-variant-numeric:tabular-nums; }
.wait-device { display:grid; grid-template-columns:auto 1fr auto; gap:var(--space-2); align-items:center; min-height:28px; }
.wait-device + .wait-device { border-top:var(--panel-border); }
.wait-device strong { font-size:var(--font-body); font-weight:600; }
.wait-device small { color:var(--text-color-3); font-weight:400; }
</style>
