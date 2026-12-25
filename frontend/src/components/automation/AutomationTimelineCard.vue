<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import type { AutomationSchedule, AutomationStatus } from '@/types/automation'

const props = defineProps<{
  schedules: AutomationSchedule[]
  status?: AutomationStatus
  blocker?: string
  loading?: boolean
  highlightedId?: string
}>()

const emit = defineEmits<{
  highlight: [id: string]
  focus: [id: string]
}>()

const timeZone = 'Asia/Shanghai'
const now = ref(new Date())
let timer: ReturnType<typeof setInterval> | undefined

onMounted(() => {
  timer = setInterval(() => {
    now.value = new Date()
  }, 60_000)
})
onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})

function dateKey(date: Date) {
  return new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
}

function parseMinutes(runTime: string) {
  const [h, m] = runTime.split(':').map(Number)
  if (!Number.isFinite(h) || !Number.isFinite(m)) return 0
  return Math.max(0, Math.min(1439, h * 60 + m))
}

const nowParts = computed(() => {
  const formatted = new Intl.DateTimeFormat('en-GB', {
    timeZone, hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(now.value)
  const [h, m] = formatted.split(':').map(Number)
  const minutes = (Number.isFinite(h) ? h % 24 : 0) * 60 + (Number.isFinite(m) ? m : 0)
  return { label: formatted, pct: (minutes / 1440) * 100 }
})

const nextSchedule = computed<{ item: AutomationSchedule; time: number } | null>(() => {
  if (props.blocker) return null
  const candidates = props.schedules
    .filter(item => item.enabled && item.next_run_at)
    .map(item => ({ item, time: Date.parse(item.next_run_at) }))
    .filter(entry => Number.isFinite(entry.time))
    .sort((a, b) => a.time - b.time)
  return candidates.at(0) ?? null
})

function formatNextLabel(timestamp: number) {
  const target = new Date(timestamp)
  const todayKey = dateKey(now.value)
  const tomorrowKey = dateKey(new Date(now.value.getTime() + 86_400_000))
  const targetKey = dateKey(target)
  const clock = new Intl.DateTimeFormat('en-GB', {
    timeZone, hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(target)
  if (targetKey === todayKey) return `今日 ${clock}`
  if (targetKey === tomorrowKey) return `明日 ${clock}`
  const md = new Intl.DateTimeFormat('zh-CN', {
    timeZone, month: '2-digit', day: '2-digit',
  }).format(target).replace(/\//g, '/')
  return `${md} ${clock}`
}

const heroText = computed(() => {
  if (props.blocker) return '—'
  if (!nextSchedule.value) return props.loading ? '—' : '暂无计划'
  return formatNextLabel(nextSchedule.value.time)
})

const heroSub = computed(() => {
  if (props.blocker) return props.blocker
  if (!nextSchedule.value) {
    if (props.loading) return '正在读取调度计划…'
    if (props.schedules.some(item => item.enabled)) return '下次执行时间待确认'
    return props.schedules.length ? '当前定时任务均已暂停' : '创建任务后将自动按时间表推送'
  }
  return nextSchedule.value.item.name
})

const sortedLanes = computed(() => [...props.schedules]
  .map(item => ({
    item,
    minutes: parseMinutes(item.run_time),
    pct: (parseMinutes(item.run_time) / 1440) * 100,
    isCombined: item.report_period === 'custom_time' && item.query_window?.layout === 'production',
  }))
  .sort((a, b) => a.minutes - b.minutes || a.item.name.localeCompare(b.item.name, 'zh-CN')))

const summary = computed(() => props.status?.summary)
</script>

<template>
  <Card class="timeline-card min-w-0 gap-[var(--surface-gap-wide)] rounded-[var(--surface-radius)] p-[var(--surface-padding)] sm:p-[var(--surface-padding-wide)]">
    <div class="flex flex-wrap items-end justify-between gap-4">
      <div class="min-w-0">
        <div class="text-xs text-muted-foreground">下一次自动推送</div>
        <Skeleton v-if="loading && !schedules.length" class="mt-2 h-9 w-44" />
        <div v-else class="mt-1 flex flex-wrap items-baseline gap-2.5 tabular-nums">
          <span class="timeline-hero-time font-semibold leading-none tracking-[-0.03em] text-foreground">
            {{ heroText }}
          </span>
          <span class="truncate text-sm text-muted-foreground">{{ heroSub }}</span>
        </div>
      </div>

      <div class="flex shrink-0 items-center gap-5 text-xs tabular-nums">
        <div>
          <div class="text-muted-foreground">已启用</div>
          <div class="timeline-kpi-val mt-0.5 font-semibold text-foreground">
            {{ summary ? `${summary.schedule_enabled} / ${summary.schedule_total}` : '—' }}
          </div>
        </div>
        <div>
          <div class="text-muted-foreground">SMTP 已接收</div>
          <div class="timeline-kpi-val mt-0.5 font-semibold text-foreground">
            {{ summary ? `${summary.delivery_sent} 封` : '—' }}
          </div>
        </div>
        <div>
          <div class="text-muted-foreground">等待 / 重试</div>
          <div class="timeline-kpi-val mt-0.5 font-semibold text-foreground">
            {{ summary ? `${summary.delivery_pending} 条` : '—' }}
          </div>
        </div>
      </div>
    </div>

    <!-- Exact-coordinate 24h swimlane timeline -->
    <div class="swimlane-panel rounded-xl">
      <div class="flex items-center pb-1.5 text-xs text-muted-foreground">
        <div class="swimlane-axis-lbl shrink-0">计划时间轴</div>
        <div class="flex flex-1 justify-between font-mono">
          <span>00:00</span>
          <span>06:00</span>
          <span>12:00</span>
          <span>18:00</span>
          <span>24:00</span>
        </div>
      </div>

      <div v-if="loading && !sortedLanes.length" class="space-y-2 py-1">
        <Skeleton class="h-7 w-full" />
        <Skeleton class="h-7 w-full" />
      </div>
      <div v-else-if="!sortedLanes.length" class="flex h-14 items-center justify-center text-xs text-muted-foreground">
        {{ status ? '暂无定时任务，新建后将在此按时间坐标排布' : '定时任务暂不可用' }}
      </div>
      <div v-else class="relative">
        <div class="swimlane-needle-track pointer-events-none absolute inset-y-0 right-1.5" aria-hidden="true">
          <span class="live-needle" :style="{ left: `${nowParts.pct.toFixed(2)}%` }" :title="`当前 ${nowParts.label}`" />
        </div>
        <Button variant="ghost"
          v-for="{ item, pct, isCombined } in sortedLanes"
          :key="item.schedule_id"
          type="button"
          data-slot="timeline-lane"
          class="swimlane-row flex w-full gap-0 rounded-lg px-1.5 py-0 text-left font-normal"
          :class="{ 'is-active': highlightedId === item.schedule_id, 'is-paused': !item.enabled }"
          :style="{ '--lane-tint': !item.enabled ? 'var(--home-prof)' : isCombined ? 'var(--home-weld)' : 'var(--home-cut)', '--lane-text': !item.enabled ? 'var(--home-prof-text)' : isCombined ? 'var(--home-weld-text)' : 'var(--home-cut-text)' }"
          :title="`${item.name} · ${item.run_time}`"
          @mouseenter="emit('highlight', item.schedule_id)"
          @mouseleave="emit('highlight', '')"
          @click="emit('focus', item.schedule_id)"
        >
          <span class="swimlane-row-lbl flex shrink-0 items-center gap-2 pr-2">
            <i class="size-1.5 shrink-0 rounded-full" style="background: var(--lane-tint)" aria-hidden="true" />
            <span class="truncate text-xs font-medium text-foreground">{{ item.name }}</span>
          </span>
          <span class="swimlane-grid relative flex h-full flex-1 items-center">
            <span class="absolute inset-x-0 h-px bg-border/70" aria-hidden="true" />
            <span
              class="lane-pill absolute inline-flex -translate-x-1/2 items-center gap-1 rounded-full px-2 font-mono text-xs tabular-nums"
              :style="{ left: `${pct.toFixed(2)}%` }"
            >
              <i class="size-1.5 rounded-full" style="background: var(--lane-tint)" aria-hidden="true" />
              {{ item.run_time }}
            </span>
          </span>
        </Button>
      </div>
    </div>
  </Card>
</template>

<style scoped>
.timeline-card {
  box-shadow: var(--surface-shadow);
  padding: clamp(20px, 1.5cqi, 28px);
  gap: clamp(20px, 1.45cqi, 28px);
}
.timeline-hero-time {
  font-size: clamp(30px, 2.35cqi, 42px);
}
.timeline-kpi-val {
  font-size: clamp(14px, 1.05cqi, 18px);
}
.swimlane-panel {
  --lane-label-w: clamp(128px, 10cqi, 176px);
  padding: clamp(12px, 1.1cqi, 20px);
  background: var(--surface-subtle);
  border: 1px solid var(--surface-inset-border);
  box-shadow: inset 0 1px 2px light-dark(rgb(0 0 0 / .018), rgb(0 0 0 / .24));
}
.swimlane-axis-lbl {
  width: var(--lane-label-w);
}
.swimlane-row-lbl {
  width: calc(var(--lane-label-w) - 6px);
}
.swimlane-needle-track {
  left: var(--lane-label-w);
}
.swimlane-grid {
  background-image: linear-gradient(to right, var(--surface-edge) 1px, transparent 1px);
  background-size: 25% 100%;
}
.swimlane-row {
  height: clamp(32px, 2.5cqi, 44px);
  transition: background-color 140ms ease, opacity 160ms ease;
}
.swimlane-row.is-paused {
  opacity: 0.48;
}
.swimlane-row:is(:hover, :focus-visible, .is-active) {
  background: var(--surface-row-hover);
}
.lane-pill {
  height: clamp(20px, 1.6cqi, 26px);
  background: light-dark(#ffffff, #232327);
  color: var(--lane-text);
  border: 1px solid color-mix(in srgb, var(--lane-tint) 48%, var(--surface-edge));
  box-shadow: 0 1px 3px light-dark(rgb(0 0 0 / .06), rgb(0 0 0 / .35));
}
@media (max-width: 640px) {
  .swimlane-panel {
    --lane-label-w: 108px;
  }
}
.swimlane-row.is-paused .lane-pill {
  background: transparent;
  border-style: dashed;
  border-color: var(--border);
  box-shadow: none;
}
.live-needle {
  position: absolute;
  inset-block: 0;
  width: 1.5px;
  background: var(--foreground);
  opacity: 0.65;
  pointer-events: none;
}
.live-needle::before {
  content: "";
  position: absolute;
  top: -3px;
  left: -2.75px;
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--foreground);
}
</style>
