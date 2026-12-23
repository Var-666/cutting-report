<script setup lang="ts">
import { computed } from 'vue'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Button } from '@/components/ui/button'
import { formatDeviceDisplay } from '@/utils/deviceDisplay'
import type { AlarmCenterIncident } from '@/api/generated/types.gen'

const props = defineProps<{
  incidents: AlarmCenterIncident[]
  openCount: number
  allTotal: number
  reportCount: number
  hasMonitorBlindSpot: boolean
  blindSpotText: string
  currentTime: Date
  selectedId: string
  loading?: boolean
  error?: string
  durationLabel: (item: AlarmCenterIncident) => string
}>()

const emit = defineEmits<{
  select: [id: string]
  filterOpen: []
  retry: []
}>()

const severityRank: Record<string, number> = { critical: 0, high: 1, warning: 2 }

function elapsedMinutes(item: AlarmCenterIncident) {
  if (!item.first_start_time) return 0
  const ms = props.currentTime.getTime() - Date.parse(item.first_start_time)
  return Number.isFinite(ms) && ms > 0 ? ms / 60_000 : 0
}

const openRows = computed(() => props.incidents
  .filter(item => item.status === 'open')
  .map(item => ({ item, minutes: elapsedMinutes(item) }))
  .sort((a, b) => (severityRank[a.item.severity] ?? 9) - (severityRank[b.item.severity] ?? 9) || b.minutes - a.minutes))

const visibleBars = computed(() => openRows.value.slice(0, 5))
const remainingOpen = computed(() => Math.max(0, props.openCount - visibleBars.value.length))
const maxMinutes = computed(() => Math.max(...visibleBars.value.map(entry => entry.minutes), 60))

function formatAxisSpan(minutes: number) {
  if (minutes >= 1440) return `${Math.round(minutes / 1440)} 天前`
  if (minutes >= 120) return `${Math.round(minutes / 60)} 小时前`
  return `${Math.round(minutes)} 分钟前`
}

const axisStartLabel = computed(() => formatAxisSpan(maxMinutes.value))
const axisMidLabel = computed(() => formatAxisSpan(maxMinutes.value / 2))
const longestText = computed(() => {
  const longest = [...visibleBars.value].sort((a, b) => b.minutes - a.minutes).at(0)
  return longest ? props.durationLabel(longest.item) : ''
})

function barWidth(minutes: number) {
  if (minutes <= 0 || maxMinutes.value <= 0) return '12%'
  // Gentle sqrt scaling keeps brief critical faults readable beside multi-hour alerts; exact durations print on the right.
  return `${Math.max(12, Math.round(Math.sqrt(minutes / maxMinutes.value) * 100))}%`
}

function severityColor(severity: string) {
  if (severity === 'critical') return { dot: 'var(--home-err)', text: 'var(--home-err-text)' }
  if (severity === 'high') return { dot: 'var(--home-weld)', text: 'var(--home-weld-text)' }
  return { dot: 'var(--home-prof)', text: 'var(--home-prof-text)' }
}
</script>

<template>
  <Card class="ruler-card min-w-0 gap-4 rounded-2xl p-5 sm:p-6">
    <!-- Loading -->
    <div v-if="loading && !incidents.length && !error" class="space-y-3" role="status">
      <span class="sr-only">正在读取活跃告警持续时长…</span>
      <Skeleton class="h-8 w-52" aria-hidden="true" />
      <Skeleton class="h-9 w-full rounded-lg" aria-hidden="true" />
    </div>

    <!-- Error without cached data -->
    <div v-else-if="error && !incidents.length" class="flex flex-wrap items-center justify-between gap-3" role="alert">
      <div class="flex items-center gap-3">
        <i class="size-2.5 shrink-0 rounded-full" style="background: var(--home-err)" aria-hidden="true" />
        <div>
          <div class="text-base font-semibold text-foreground">告警数据读取失败</div>
          <div class="text-xs text-muted-foreground">当前告警状态未知，请重试读取</div>
        </div>
      </div>
      <Button size="sm" variant="outline" @click="emit('retry')">重试</Button>
    </div>

    <!-- Zero open alarms: never mask blind spots as healthy! -->
    <template v-else-if="openCount === 0">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div class="flex items-center gap-3">
          <i
            class="size-2.5 shrink-0 rounded-full"
            :style="{
              background: hasMonitorBlindSpot ? 'var(--home-weld)' : 'var(--home-ok)',
              boxShadow: hasMonitorBlindSpot ? '0 0 0 4px var(--home-weld-soft)' : '0 0 0 4px var(--home-cut-soft)',
            }"
            aria-hidden="true"
          />
          <div>
            <div class="text-lg font-semibold tracking-tight text-foreground">
              {{ hasMonitorBlindSpot ? '暂无已采集的未解除告警' : '所有设备运行平稳' }}
            </div>
            <div class="text-xs text-muted-foreground tabular-nums">
              <template v-if="hasMonitorBlindSpot">{{ blindSpotText }}</template>
              <template v-else>历史共 {{ allTotal }} 条 · 已生成报告 {{ reportCount }} 份</template>
            </div>
          </div>
        </div>
      </div>
      <div
        class="calm-horizon rounded-full"
        :style="{ '--horizon-color': hasMonitorBlindSpot ? 'var(--home-weld)' : 'var(--home-ok)' }"
        aria-hidden="true"
      />
    </template>

    <!-- Open alarms exist, but none visible on current filtered page -->
    <div v-else-if="!visibleBars.length" class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-baseline gap-3">
        <span class="inline-flex items-center gap-2">
          <i class="pulse-err size-2 rounded-full" style="background: var(--home-err)" aria-hidden="true" />
          <span class="ruler-hero-count font-semibold leading-none tracking-[-0.04em] text-foreground tabular-nums">{{ openCount }}</span>
        </span>
        <span class="text-sm font-medium text-foreground">项持续告警</span>
      </div>
      <Button size="sm" variant="outline" @click="emit('filterOpen')">查看当前异常</Button>
    </div>

    <!-- Signature Instrument: Live Elapsed-Duration Ruler -->
    <template v-else>
      <div class="flex flex-wrap items-baseline justify-between gap-3">
        <div class="flex flex-wrap items-baseline gap-3">
          <span class="inline-flex items-center gap-2">
            <i class="pulse-err size-2 rounded-full" style="background: var(--home-err)" aria-hidden="true" />
            <span class="ruler-hero-count font-semibold leading-none tracking-[-0.04em] text-foreground tabular-nums">{{ openCount }}</span>
          </span>
          <span class="text-sm font-medium text-foreground">项持续告警</span>
        </div>
        <span v-if="longestText" class="font-mono text-xs text-muted-foreground tabular-nums">最长 {{ longestText }}</span>
      </div>

      <div class="ruler-board pt-1">
        <div class="flex items-center pb-2 text-xs text-muted-foreground">
          <div class="ruler-col-lbl shrink-0">活跃事件</div>
          <div class="flex flex-1 justify-between pr-2 font-mono">
            <span>{{ axisStartLabel }}</span>
            <span class="hidden sm:inline">{{ axisMidLabel }}</span>
            <span class="font-sans font-semibold text-foreground">现在</span>
          </div>
          <div class="ruler-col-dur shrink-0 text-right">持续时长</div>
        </div>

        <div class="relative space-y-1">
          <div class="ruler-now-track pointer-events-none absolute inset-y-0" aria-hidden="true">
            <span class="ruler-now-line" />
          </div>

          <button
            v-for="{ item, minutes } in visibleBars"
            :key="item.incident_id"
            type="button"
            data-slot="duration-bar"
            class="ruler-row flex w-full items-center rounded-lg border-0 bg-transparent px-1.5 text-left outline-none"
            :aria-pressed="selectedId === item.incident_id"
            :title="`${item.alarm_desc || '--'} · ${durationLabel(item)}`"
            @click="emit('select', item.incident_id)"
          >
            <span class="ruler-row-lbl flex shrink-0 items-center gap-2 pr-3">
              <i class="size-2 shrink-0 rounded-full" :style="{ background: severityColor(item.severity).dot }" aria-hidden="true" />
              <span class="truncate text-[13px] font-medium text-foreground">{{ item.alarm_desc || '--' }}</span>
              <span class="hidden shrink-0 text-xs text-muted-foreground md:inline">{{ formatDeviceDisplay(item.machine_no).replace('切割机', '') }}</span>
            </span>

            <span class="ruler-grid relative flex h-full flex-1 items-center justify-end pr-0.5">
              <span
                class="span-bar"
                :style="{
                  width: barWidth(minutes),
                  '--bar-solid': severityColor(item.severity).dot,
                  background: `linear-gradient(90deg, color-mix(in srgb, ${severityColor(item.severity).dot} 22%, transparent), ${severityColor(item.severity).dot})`,
                }"
              />
            </span>

            <span class="ruler-col-dur shrink-0 pl-3 text-right text-xs font-semibold tabular-nums" :style="{ color: severityColor(item.severity).text }">
              {{ durationLabel(item) }}
            </span>
          </button>
        </div>

        <div v-if="remainingOpen > 0" class="pt-2 text-right">
          <button
            type="button"
            data-slot="overflow-link"
            class="cursor-pointer border-0 bg-transparent p-0 text-xs font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
            @click="emit('filterOpen')"
          >
            另 {{ remainingOpen }} 条见当前异常 ↗
          </button>
        </div>
      </div>
    </template>
  </Card>
</template>

<style scoped>
.ruler-card {
  padding: clamp(20px, 1.5cqi, 28px);
  gap: clamp(16px, 1.3cqi, 24px);
  box-shadow: var(--surface-shadow);
}
.ruler-hero-count {
  font-size: clamp(28px, 2.25cqi, 40px);
}
.ruler-board {
  --ruler-lbl-w: clamp(194px, 15cqi, 280px);
  --ruler-dur-w: clamp(104px, 7.5cqi, 136px);
}
.ruler-col-lbl {
  width: var(--ruler-lbl-w);
}
.ruler-row-lbl {
  width: calc(var(--ruler-lbl-w) - 6px);
}
.ruler-col-dur {
  width: var(--ruler-dur-w);
}
.ruler-now-track {
  left: var(--ruler-lbl-w);
  right: var(--ruler-dur-w);
}
.ruler-grid {
  background-image: linear-gradient(to right, var(--surface-edge) 1px, transparent 1px);
  background-size: 25% 100%;
}
.ruler-row {
  height: clamp(36px, 2.65cqi, 48px);
  transition: background-color 140ms ease;
}
.ruler-row:is(:hover, :focus-visible, [aria-pressed="true"]) {
  background: light-dark(rgb(0 0 0 / .04), rgb(255 255 255 / .055));
}
.span-bar {
  --span-h: clamp(10px, 0.78cqi, 14px);
  position: relative;
  height: var(--span-h);
  border-radius: 999px;
  transition: width 300ms var(--ease-arrive);
}
.span-bar::after {
  content: "";
  position: absolute;
  right: -3px;
  top: 50%;
  transform: translateY(-50%);
  width: var(--span-h);
  height: var(--span-h);
  border-radius: 999px;
  background: var(--bar-solid);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--bar-solid) 24%, transparent);
}
@media (max-width: 640px) {
  .ruler-board {
    --ruler-lbl-w: 144px;
    --ruler-dur-w: 88px;
  }
}
.ruler-now-line {
  position: absolute;
  inset-block: 0;
  right: 0;
  width: 1.5px;
  background: var(--foreground);
  opacity: 0.52;
  pointer-events: none;
}
.calm-horizon {
  height: 2px;
  background: linear-gradient(90deg, transparent, var(--horizon-color) 25%, var(--horizon-color) 75%, transparent);
  opacity: 0.72;
}
@keyframes alarm-pulse-ring {
  0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--home-err) 45%, transparent); }
  70% { box-shadow: 0 0 0 6px transparent; }
  100% { box-shadow: 0 0 0 0 transparent; }
}
.pulse-err {
  animation: alarm-pulse-ring 2s ease-out infinite;
}
@media (prefers-reduced-motion: reduce) {
  .pulse-err { animation: none; }
}
</style>
