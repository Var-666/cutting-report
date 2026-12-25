<script setup lang="ts">
import { Empty } from '@/components/ui/empty'
import { computed } from 'vue'
import { MoreHorizontal, Send } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Switch } from '@/components/ui/switch'
import AppIcon from '@/components/common/AppIcon.vue'
import AutomationRunProgress from './AutomationRunProgress.vue'
import { formatChineseDateTime } from '../../utils/dateDisplay'
import { formatDeviceDisplay } from '../../utils/deviceDisplay'
import type { AutomationExecution, AutomationSchedule } from '../../types/automation'

const props = defineProps<{
  schedules: AutomationSchedule[]
  searching?: boolean
  runningScheduleIds?: string[]
  cancellableScheduleIds?: string[]
  updatingScheduleIds?: ReadonlySet<string>
  executions?: Partial<Record<string, AutomationExecution>>
  reportLabels: Record<string, string>
  scheduleLabels: Record<string, string>
  highlightedId?: string
  blocker?: string
}>()

const emit = defineEmits<{
  run: [item: AutomationSchedule]
  cancel: [execution: AutomationExecution]
  edit: [item: AutomationSchedule]
  toggle: [item: AutomationSchedule]
  remove: [item: AutomationSchedule]
  highlight: [id: string]
}>()

const weekdayNames = ['一', '二', '三', '四', '五', '六', '日']

function parseTimeParts(runTime: string) {
  const [rawH = '00', rawM = '00'] = runTime.split(':')
  const hour = Number(rawH)
  const minute = Number(rawM)
  const safeH = Number.isFinite(hour) ? hour : 0
  const safeM = Number.isFinite(minute) ? minute : 0
  return {
    hh: String(safeH).padStart(2, '0'),
    mm: String(safeM).padStart(2, '0'),
    hourDeg: ((safeH % 12) + safeM / 60) * 30,
    minDeg: safeM * 6,
  }
}

function frequencyLabel(item: AutomationSchedule) {
  if (item.frequency === 'weekly') return `每周${weekdayNames[(item.weekday || 1) - 1]}`
  if (item.frequency === 'monthly') return `每月 ${String(item.month_day).padStart(2, '0')} 日`
  return '每日'
}

function shortNextLabel(value: string | null | undefined) {
  if (!value) return '待调度'
  const parsed = Date.parse(value)
  if (!Number.isFinite(parsed)) return formatChineseDateTime(value, '', 'Asia/Shanghai')
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date(parsed))
  const month = parts.find(part => part.type === 'month')?.value
  const day = parts.find(part => part.type === 'day')?.value
  return month && day ? `${month}/${day}` : formatChineseDateTime(value, '', 'Asia/Shanghai')
}

function ratioSegments(item: AutomationSchedule) {
  const sent = item.sent_count || 0
  const failed = item.failed_count || 0
  const total = sent + failed
  if (!total) return { sentPct: 0, failPct: 0, total: 0 }
  return {
    sentPct: (sent / total) * 100,
    failPct: (failed / total) * 100,
    total,
  }
}

function monogram(email: string) {
  const local = email.split('@')[0]?.trim() ?? ''
  return local ? local.slice(0, 1).toUpperCase() : '@'
}

const cards = computed(() => props.schedules.map(item => {
  const isCombined = item.report_period === 'custom_time' && item.query_window?.layout === 'production'
  const scopeLabel = item.report_period === 'custom_time'
    ? (isCombined ? '综合报表 · 切割与焊接' : '综合报表 · 切割设备')
    : `${props.reportLabels[item.report_type]} · ${formatDeviceDisplay(item.device_id)}`
  const tone = !item.enabled
    ? { tint: 'var(--home-prof)', text: 'var(--home-prof-text)', soft: 'var(--home-prof-soft)' }
    : isCombined
      ? { tint: 'var(--home-weld)', text: 'var(--home-weld-text)', soft: 'var(--home-weld-soft)' }
      : { tint: 'var(--home-cut)', text: 'var(--home-cut-text)', soft: 'var(--home-cut-soft)' }
  const statusText = props.scheduleLabels[item.last_status || ''] || item.last_status || '尚未执行'
  return {
    item,
    execution: props.executions?.[item.schedule_id],
    scopeLabel,
    tone,
    time: parseTimeParts(item.run_time),
    freq: frequencyLabel(item),
    nextShort: shortNextLabel(item.next_run_at),
    ratio: ratioSegments(item),
    statusText,
    busy: Boolean(props.updatingScheduleIds?.has(item.schedule_id)),
    running: Boolean(props.runningScheduleIds?.includes(item.schedule_id)),
  }
}))
</script>

<template>
  <Empty
    v-if="!schedules.length"
    class="flex min-h-28 flex-row p-4 md:p-4 items-center justify-center gap-2 rounded-[var(--surface-radius)] border border-border/60 bg-card text-sm text-muted-foreground"
    role="status"
  >
    <AppIcon name="calendar" :size="17" />
    {{ searching ? '未找到匹配的定时任务' : '尚未创建定时任务' }}
  </Empty>

  <div v-else class="grid min-w-0 grid-cols-1 items-stretch gap-4 md:grid-cols-2 xl:grid-cols-4" aria-label="定时任务列表">
    <article
      v-for="{ item, execution, scopeLabel, tone, time, freq, nextShort, ratio, statusText, busy, running } in cards"
      :key="item.schedule_id"
      :data-schedule-id="item.schedule_id"
      class="sched-card flex min-w-0 flex-col justify-between rounded-[var(--surface-radius)]"
      :class="[item.enabled ? 'is-live' : 'is-paused', { 'is-highlight': highlightedId === item.schedule_id }]"
      :style="{ '--card-tint': tone.tint, '--card-text': tone.text, '--card-soft': tone.soft }"
      :aria-label="item.name"
      @mouseenter="emit('highlight', item.schedule_id)"
      @mouseleave="emit('highlight', '')"
    >
      <!-- Header -->
      <header class="flex items-start justify-between gap-2">
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <i
              class="size-2 shrink-0 rounded-full"
              :style="{ background: tone.tint, boxShadow: item.enabled ? `0 0 0 3px ${tone.soft}` : 'none' }"
              aria-hidden="true"
            />
            <h3 class="truncate text-sm font-semibold tracking-tight text-foreground" :title="item.name">{{ item.name }}</h3>
          </div>
          <p class="mt-1 truncate pl-4 text-xs text-muted-foreground" :title="scopeLabel">{{ scopeLabel }}</p>
        </div>

        <Switch
          :model-value="item.enabled"
          :disabled="busy"
          :aria-label="`${item.enabled ? '暂停' : '启用'}：${item.name}`"
          class="mt-0.5 shrink-0 data-[state=checked]:bg-foreground [&_[data-slot=switch-thumb]]:data-[state=checked]:bg-background"
          @update:model-value="() => emit('toggle', item)"
        />
      </header>

      <!-- Horological Clock Hero: live SVG dial + two-part HH:MM -->
      <div class="flex items-center gap-3.5 pt-0.5">
        <svg class="mini-dial shrink-0" viewBox="0 0 36 36" fill="none" aria-hidden="true">
          <circle
            cx="18" cy="18" r="15.5"
            stroke="currentColor" stroke-opacity="0.16" stroke-width="1"
            fill="var(--card)" :fill-opacity="item.enabled ? 0.78 : 0.4"
          />
          <circle cx="18" cy="5.5" r="0.9" fill="currentColor" fill-opacity="0.35" />
          <circle cx="30.5" cy="18" r="0.9" fill="currentColor" fill-opacity="0.35" />
          <circle cx="18" cy="30.5" r="0.9" fill="currentColor" fill-opacity="0.35" />
          <circle cx="5.5" cy="18" r="0.9" fill="currentColor" fill-opacity="0.35" />
          <line
            x1="18" y1="18" x2="18" y2="11"
            stroke="currentColor" :stroke-opacity="item.enabled ? 0.85 : 0.35"
            stroke-width="1.6" stroke-linecap="round"
            :transform="`rotate(${time.hourDeg} 18 18)`"
          />
          <line
            x1="18" y1="18" x2="18" y2="7.5"
            :stroke="tone.tint"
            stroke-width="1.5" stroke-linecap="round"
            :transform="`rotate(${time.minDeg} 18 18)`"
          />
          <circle cx="18" cy="18" r="1.8" :fill="tone.tint" />
        </svg>

        <div class="min-w-0 tabular-nums">
          <div class="sched-clock-val font-semibold leading-none tracking-[-0.04em]" :class="item.enabled ? 'text-foreground' : 'text-muted-foreground'">
            {{ time.hh }}<span class="clock-colon">:</span>{{ time.mm }}
          </div>
          <div class="mt-1.5 truncate text-xs" :style="{ color: item.enabled ? tone.text : 'var(--muted-foreground)' }">
            {{ item.enabled ? `${freq} · ${blocker || `下次 ${nextShort}`}` : '已暂停自动执行' }}
          </div>
        </div>
      </div>

      <!-- Consistent recessed inner capsule -->
      <AutomationRunProgress
        v-if="execution"
        :execution="execution"
        :cancellable="cancellableScheduleIds?.includes(item.schedule_id)"
        @cancel="emit('cancel', execution)"
      />
      <div v-else class="card-capsule flex flex-col justify-between gap-2 rounded-xl text-xs tabular-nums">
        <div class="flex items-center justify-between gap-2">
          <span class="truncate text-muted-foreground" :title="`上次结果：${statusText}`">{{ statusText }}</span>
          <span class="shrink-0" :style="{ color: item.failed_count ? 'var(--home-err-text)' : 'var(--muted-foreground)' }">
            {{ item.sent_count || 0 }} 已接收<template v-if="item.failed_count"> · {{ item.failed_count }} 失败</template>
          </span>
        </div>
        <div class="card-capsule-bar flex w-full overflow-hidden rounded-full" style="background: var(--capsule-track)">
          <span v-if="ratio.sentPct > 0" :style="{ width: `${ratio.sentPct}%`, background: item.enabled ? tone.tint : 'var(--home-prof)' }" />
          <span v-if="ratio.failPct > 0" :style="{ width: `${ratio.failPct}%`, background: 'var(--home-err)' }" />
        </div>
      </div>

      <!-- Footer (preserves .card-actions & button[aria-haspopup="dialog"] for tests) -->
      <footer class="card-actions flex items-center justify-between gap-2 border-t px-0 pb-0 pt-3" style="border-color: var(--surface-edge)">
        <div class="flex min-w-0 items-center" :title="item.recipients.join('、')">
          <div class="flex shrink-0 items-center">
            <span
              v-for="(email, index) in item.recipients.slice(0, 3)"
              :key="email"
              class="avatar-dot inline-flex size-6 items-center justify-center rounded-full text-xs font-medium text-muted-foreground"
              :style="{ background: index === 0 ? 'var(--capsule-track)' : index === 1 ? 'var(--muted)' : 'var(--background)' }"
            >
              {{ monogram(email) }}
            </span>
          </div>
          <span class="ml-1.5 shrink-0 text-xs text-muted-foreground tabular-nums">{{ item.recipients.length }} 人</span>
        </div>

        <div class="flex shrink-0 items-center gap-0.5">
          <Button
            size="xs"
            variant="ghost"
            class="send-trigger h-7 gap-1 px-2 text-xs font-medium text-muted-foreground"
            aria-haspopup="dialog"
            :disabled="running || busy"
            @click="emit('run', item)"
          >
            <Send class="size-3" />
            {{ running ? '执行中' : '发送' }}
          </Button>

          <DropdownMenu>
            <DropdownMenuTrigger as-child>
              <Button size="icon-xs" variant="ghost" class="size-7 text-muted-foreground" :aria-label="`更多操作：${item.name}`" :disabled="busy">
                <MoreHorizontal class="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" side="top" class="w-32">
              <DropdownMenuItem class="text-xs" @select="emit('edit', item)">编辑设置</DropdownMenuItem>
              <DropdownMenuItem class="text-xs" variant="destructive" @select="emit('remove', item)">删除任务</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </footer>
    </article>
  </div>
</template>

<style scoped>
.sched-card {
  --capsule-track: light-dark(rgb(0 0 0 / .075), rgb(255 255 255 / .10));
  padding: clamp(16px, 1.35cqi, 24px);
  gap: clamp(16px, 1.25cqi, 22px);
  border: 1px solid var(--surface-edge);
  transition: transform 180ms var(--ease-arrive), box-shadow 180ms var(--ease-arrive), border-color 180ms ease, background-color 180ms ease;
}
.sched-clock-val {
  font-size: clamp(30px, 2.2cqi, 38px);
}
.sched-card.is-live {
  background:
    radial-gradient(120% 80% at 0% 0%, color-mix(in srgb, var(--card-tint) 8%, transparent), transparent 60%),
    var(--card);
  box-shadow: inset 0 1px 0 light-dark(rgb(255 255 255 / .72), rgb(255 255 255 / .055)), var(--surface-shadow);
}
.sched-card:is(:hover, .is-highlight) {
  border-color: color-mix(in srgb, var(--card-tint) 42%, var(--surface-edge));
  box-shadow: var(--surface-raised);
}
@media (prefers-reduced-motion: no-preference) {
  .sched-card:is(:hover, .is-highlight) {
    transform: translateY(-2px);
  }
  .sched-card:hover .mini-dial {
    transform: scale(1.06);
  }
}
.sched-card.is-paused {
  background: color-mix(in srgb, var(--card) 45%, var(--background));
  box-shadow: none;
}
.sched-card.is-paused:hover {
  background: color-mix(in srgb, var(--card) 75%, var(--background));
  border-color: var(--border);
}
.clock-colon {
  opacity: 0.38;
  margin-inline: 1px;
}
.card-capsule {
  min-height: clamp(56px, 4.2cqi, 74px);
  padding: clamp(8px, 0.75cqi, 13px) clamp(12px, 1cqi, 16px);
  background: light-dark(rgb(0 0 0 / .038), rgb(255 255 255 / .05));
  border: 1px solid color-mix(in srgb, var(--surface-edge) 70%, transparent);
}
.card-capsule-bar {
  height: clamp(6px, 0.48cqi, 8px);
}
.mini-dial {
  width: clamp(36px, 2.75cqi, 48px);
  height: clamp(36px, 2.75cqi, 48px);
  color: var(--muted-foreground);
  transition: transform 220ms var(--ease-arrive);
}
.avatar-dot {
  border: 1.5px solid var(--card);
  margin-left: -7px;
}
.avatar-dot:first-child {
  margin-left: 0;
}
.sched-card:hover .send-trigger {
  color: var(--foreground);
  background: light-dark(rgb(0 0 0 / .045), rgb(255 255 255 / .07));
}
</style>
