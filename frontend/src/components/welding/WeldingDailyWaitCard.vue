<script setup lang="ts">
import { computed } from 'vue'
import type { WeldingDailyWait } from '@/api/generated/types.gen'
import { weldingDailyWaitSource } from '@/api/welding'
import { useReportSeries } from '@/composables/useReportSeries'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import { weldingDisplay } from '@/utils/weldingReport'

const props = defineProps<{ lineId: string; day: string; devices: number[]; refresh: number; active: boolean }>()
const { data, loading, error } = useReportSeries<WeldingDailyWait>(
  () => weldingDailyWaitSource(props.lineId, props.day), () => props.refresh, () => props.active)
const status = computed(() => data.value?.meta?.report_data)
const busy = computed(() => loading.value || Boolean(!error.value && status.value?.refreshing))

const dayLabel = computed(() => props.day ? props.day.slice(5) : '')

const deviceRows = computed(() => {
  if (!data.value) return []
  const byDevice = new Map(data.value.rows.map(row => [row.device_no, row]))
  const numbers = new Set([...props.devices, ...byDevice.keys()])
  return [...numbers].sort((a, b) => a - b).map(number => {
    const row = byDevice.get(number)
    const powerOn = row?.power_on_hours ?? null
    const welding = row?.welding_hours ?? null
    const waiting = row?.waiting_hours ?? null
    const rate = row?.utilization ?? null
    const waitPct = rate !== null ? Math.max(0, 100 - rate) : 0
    const cutoff = row?.data_as_of ? row.data_as_of.slice(11, 16) : ''
    const title = rate !== null
      ? `开机 ${weldingDisplay(powerOn, 'hours', 2)} h · 焊接 ${weldingDisplay(welding, 'hours', 2)} h · 等待 ${weldingDisplay(waiting, 'hours', 2)} h${cutoff ? `（截至 ${cutoff}）` : ''}`
      : `${powerOn !== null ? `开机 ${weldingDisplay(powerOn, 'hours', 2)} h · ` : ''}等待与稼动率待核实${cutoff ? `（截至 ${cutoff}）` : ''}`
    return { number, waiting, rate, waitPct, cutoff, title }
  })
})

const lineSummary = computed(() => data.value?.summary)
</script>

<template>
  <article class="wd-wait-card" aria-label="当日稼动率与等待" :aria-busy="busy">
    <header class="wd-wait-hd">
      <div class="wd-wait-title">
        <h2>当日稼动率与等待</h2>
        <span v-if="dayLabel" class="wd-wait-date">{{ dayLabel }}</span>
      </div>
      <div class="wd-wait-legend" aria-hidden="true">
        <span><i class="is-weld" />焊接</span>
        <span><i class="is-wait" />等待</span>
      </div>
    </header>

    <div class="wd-wait-kpi">
      <div class="wd-wait-kpi-left">
        <span class="wd-wait-kpi-lbl">产线稼动率</span>
        <strong v-if="lineSummary?.utilization != null" class="wd-wait-kpi-val">
          {{ lineSummary.utilization.toFixed(1) }}<small>%</small>
        </strong>
        <span v-else class="wd-wait-kpi-pending">{{ loading ? '读取中' : error ? '读取失败' : '待核实' }}</span>
      </div>
      <span v-if="lineSummary?.waiting_hours != null" class="wd-wait-kpi-meta">
        {{ lineSummary.valid_device_count }}/{{ deviceRows.length }} 台有效 · 总等待 {{ weldingDisplay(lineSummary.waiting_hours, 'hours', 2) }} h
      </span>
    </div>

    <div v-if="deviceRows.length" class="wd-wait-col-hd" aria-hidden="true">
      <span>设备</span>
      <span>焊接 / 等待占比</span>
      <span class="r">等待</span>
      <span class="r">稼动率</span>
    </div>

    <div v-if="deviceRows.length" class="wd-wait-list" :title="error || undefined" aria-live="polite">
      <div
        v-for="device in deviceRows"
        :key="device.number"
        role="group"
        :aria-label="`设备 ${device.number}`"
        :title="device.title"
        class="wd-wait-row"
      >
        <span class="wd-wait-dev">设备 {{ device.number }}</span>
        <div class="wd-wait-track" aria-hidden="true">
          <template v-if="device.rate !== null">
            <span class="wd-seg-weld" :style="{ width: `${device.rate.toFixed(1)}%` }" />
            <span class="wd-seg-wait" :style="{ width: `${device.waitPct.toFixed(1)}%` }" />
          </template>
        </div>
        <span v-if="device.waiting !== null" class="wd-wait-detail">
          <b>{{ weldingDisplay(device.waiting, 'hours', 2) }}</b> h
        </span>
        <span v-else class="wd-wait-detail is-muted">{{ device.cutoff || '—' }}</span>
        <span v-if="device.rate !== null" class="wd-wait-rate">{{ device.rate.toFixed(1) }}<small>%</small></span>
        <span v-else class="wd-wait-pending">待核实</span>
      </div>
    </div>
    <p v-else class="wd-wait-empty" :title="error || undefined" aria-live="polite">
      {{ loading ? '正在读取设备等待与稼动率…' : error ? '读取失败' : '暂无设备记录' }}
    </p>

    <div v-if="error && deviceRows.length" class="wd-wait-foot" role="status">刷新失败，显示上次数据</div>
    <div v-else-if="busy && data && !status?.refresh_failed" class="wd-wait-foot" role="status">正在更新，显示上次数据</div>
    <ReportDataStatus v-else-if="!error && data" class="wd-wait-status" status-only :meta="data.meta" />
  </article>
</template>

<style scoped>
.wd-wait-card {
  --ww-card: light-dark(#ffffff, #1c1c1f);
  --ww-muted: light-dark(#f9fafb, #222226);
  --ww-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .08));
  --ww-track: light-dark(rgb(15 23 42 / .065), rgb(255 255 255 / .09));
  --ww-fg: light-dark(#111827, #f3f3f5);
  --ww-fg-2: light-dark(#374151, #d4d4d8);
  --ww-fg-3: light-dark(#64748b, #9ca3af);
  --ww-fg-4: light-dark(#94a3b8, #6b7280);
  --ww-teal: light-dark(#0d9488, #2dd4bf);
  --ww-teal-text: light-dark(#0f766e, #5eead4);
  --ww-amber: light-dark(#d97706, #f59e0b);
  --ww-amber-text: light-dark(#b45309, #fbbf24);
  --ww-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .14));
  --ww-shadow: light-dark(0 1px 2px rgb(15 23 42 / .03), 0 1px 2px rgb(0 0 0 / .28));

  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--ww-card);
  border: 1px solid var(--ww-border);
  border-radius: 14px;
  box-shadow: var(--ww-shadow);
  overflow: hidden;
  font-variant-numeric: tabular-nums lining-nums;
}
.wd-wait-hd {
  padding: clamp(13px, 1.05cqi, 18px) clamp(18px, 1.4cqi, 24px);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-bottom: 1px solid var(--ww-border);
}
.wd-wait-title { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.wd-wait-title h2 { margin: 0; font-size: 15px; font-weight: 650; letter-spacing: -0.01em; color: var(--ww-fg); }
.wd-wait-date { font-size: 12px; color: var(--ww-fg-3); }
.wd-wait-legend { display: inline-flex; align-items: center; gap: 10px; font-size: 11.5px; color: var(--ww-fg-3); }
.wd-wait-legend span { display: inline-flex; align-items: center; gap: 4px; }
.wd-wait-legend i { width: 6px; height: 6px; border-radius: 2px; display: inline-block; }
.wd-wait-legend i.is-weld { background: var(--ww-teal); }
.wd-wait-legend i.is-wait { background: var(--ww-amber); }

.wd-wait-kpi {
  padding: clamp(10px, 0.9cqi, 16px) clamp(18px, 1.4cqi, 24px);
  border-bottom: 1px solid var(--ww-border);
  background: var(--ww-muted);
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.wd-wait-kpi-left { display: flex; align-items: baseline; gap: 7px; }
.wd-wait-kpi-lbl { font-size: clamp(12px, 0.82cqi, 13.5px); font-weight: 500; color: var(--ww-fg-3); }
.wd-wait-kpi-val { font-size: clamp(20px, 1.55cqi, 28px); font-weight: 700; letter-spacing: -0.02em; color: var(--ww-teal-text); line-height: 1; }
.wd-wait-kpi-val small { font-size: 12px; font-weight: 550; color: var(--ww-fg-3); margin-left: 2px; }
.wd-wait-kpi-pending { font-size: 13px; font-weight: 600; color: var(--ww-amber-text); }
.wd-wait-kpi-meta { font-size: 11.5px; color: var(--ww-fg-4); white-space: nowrap; }

.wd-wait-col-hd {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 68px 58px;
  gap: 10px;
  padding: 7px clamp(18px, 1.4cqi, 24px) 2px;
  font-size: 11px;
  font-weight: 500;
  color: var(--ww-fg-4);
}
.wd-wait-col-hd .r { text-align: right; }

.wd-wait-list {
  padding: 2px clamp(18px, 1.4cqi, 24px) 10px;
  display: grid;
  flex: 1;
  align-content: start;
  max-height: clamp(180px, 16cqi, 290px);
  overflow: auto;
}
.wd-wait-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 68px 58px;
  align-items: center;
  gap: 10px;
  min-height: clamp(36px, 2.6cqi, 46px);
}
.wd-wait-row + .wd-wait-row { border-top: 1px solid var(--ww-border); }
.wd-wait-dev { font-size: 12.5px; font-weight: 600; color: var(--ww-fg); white-space: nowrap; }
.wd-wait-track { height: clamp(7px, 0.58cqi, 10px); border-radius: 99px; background: var(--ww-track); overflow: hidden; display: flex; }
.wd-seg-weld { height: 100%; background: var(--ww-teal); opacity: 0.85; }
.wd-seg-wait { height: 100%; background: var(--ww-amber); opacity: 0.82; }
.wd-wait-detail { font-size: 11.5px; color: var(--ww-fg-3); text-align: right; white-space: nowrap; }
.wd-wait-detail b { color: var(--ww-fg-2); font-weight: 600; }
.wd-wait-detail.is-muted { color: var(--ww-fg-4); }
.wd-wait-rate { font-size: 13px; font-weight: 650; color: var(--ww-teal-text); text-align: right; white-space: nowrap; }
.wd-wait-rate small { font-size: 11px; font-weight: 500; color: var(--ww-fg-3); }
.wd-wait-pending {
  justify-self: end;
  font-size: 11.5px;
  font-weight: 550;
  color: var(--ww-amber-text);
  background: var(--ww-amber-soft);
  padding: 1px 7px;
  border-radius: 99px;
  white-space: nowrap;
}
.wd-wait-empty { margin: 0; padding: 28px 18px; text-align: center; font-size: 12.5px; color: var(--ww-fg-3); }
.wd-wait-foot { padding: 6px 18px 10px; font-size: 11.5px; color: var(--ww-amber-text); }
.wd-wait-status:empty { display: none; }
</style>
