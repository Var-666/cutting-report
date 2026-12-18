<script setup lang="ts">
import { computed } from 'vue'
import type { WeldingDailyWait } from '@/api/generated/types.gen'
import { weldingDailyWaitSource } from '@/api/welding'
import { useReportSeries } from '@/composables/useReportSeries'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import { formatChineseDate } from '@/utils/dateDisplay'
import { weldingDisplay } from '@/utils/weldingReport'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'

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
  <HomeKpiCard variant="report" title="每日等待时长" icon="clock" color="rgb(var(--warning-color))"
    aria-label="每日等待时长" :aria-busy="busy">
    <template #value>
      <div v-if="devices.length" class="wait-devices" :title="error || undefined" aria-live="polite">
        <div v-for="device in devices" :key="device.number" role="group" :aria-label="`设备 ${device.number}`">
          <div class="wait-label">设备 {{ device.number }}</div>
          <p class="metric-value" :class="{ 'metric-value--duration': device.hours === null }">
            <template v-if="device.hours !== null">{{ weldingDisplay(device.hours, 'hours', 2) }} <small>h</small></template>
            <template v-else>待核实</template>
          </p>
          <div v-if="device.cutoff" class="metric-note">截至 {{ device.cutoff }}</div>
        </div>
      </div>
      <p v-else class="metric-value metric-value--duration" :title="error || undefined" aria-live="polite">
        {{ loading ? '读取中' : error ? '读取失败' : '待核实' }}
      </p>
    </template>
    <template #footer>
      <div class="metric-note">
        {{ formatChineseDate(day) }} · 全部项目
        <div v-if="error && devices.length" role="status">刷新失败，显示上次数据</div>
        <div v-else-if="busy && data && !status?.refresh_failed" role="status">正在更新，显示上次数据</div>
        <ReportDataStatus v-else-if="!error" status-only :meta="data?.meta" />
      </div>
    </template>
  </HomeKpiCard>
</template>

<style scoped>
.wait-devices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 86px), 1fr));
  gap: var(--space-2);
  max-height: 168px;
  overflow-y: auto;
}
.wait-label { color: var(--text-color-2); font-size: var(--font-auxiliary); font-weight: 600; }
.wait-devices .metric-value { flex-wrap: nowrap; }
.wait-devices .metric-note { white-space: nowrap; }
</style>
