<script setup lang="ts">
import { computed } from 'vue'
import { ArrowUpRight } from '@lucide/vue'
import { Card } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import AppIcon from '@/components/common/AppIcon.vue'
import type { OverviewRow } from '@/composables/useProductionOverview.ts'
import type { OverviewTrendPoint } from '@/api/productionOverview.ts'
import { productionLineIcon } from '@/utils/productionLines.ts'
import { formatChineseDateTime } from '@/utils/dateDisplay.ts'

const props = withDefaults(defineProps<{
  row: OverviewRow
  switching?: boolean
  maxDaily?: number
  showDemoBadge?: boolean
}>(), {
  switching: false,
  maxDaily: 0,
  showDemoBadge: true,
})
defineEmits<{ enter: []; retry: [] }>()

const result = computed(() => props.row.data?.preparing ? null : props.row.data)
const pending = computed(() => props.row.line.enabled && !result.value && !props.row.error
  && (props.row.loading || props.row.preparing || props.row.data?.preparing))

const accentVars = computed(() => {
  if (props.row.line.type === 'welding') {
    return { tint: 'var(--home-weld)', text: 'var(--home-weld-text)', soft: 'var(--home-weld-soft)' }
  }
  if (props.row.line.type === 'profile_cutting') {
    return { tint: 'var(--home-prof)', text: 'var(--home-prof-text)', soft: 'var(--home-prof-soft)' }
  }
  return { tint: 'var(--home-cut)', text: 'var(--home-cut-text)', soft: 'var(--home-cut-soft)' }
})

const secondaryMetrics = computed(() => result.value ? [result.value.metrics[0], result.value.metrics[2]].filter(Boolean) : [])
const primaryMetric = computed(() => result.value?.metrics[1] ?? null)

function formatMetric(value: number | null, precision: number) {
  if (value === null || !Number.isFinite(value)) return '暂无数据'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: precision, maximumFractionDigits: precision })
}

function formatShortTime(value: string | null | undefined, tz: string | null) {
  const full = formatChineseDateTime(value, '', tz || 'Asia/Shanghai')
  const match = full.match(/(\d{2}:\d{2})/)
  return match ? match[1] : full || '—'
}

// Build 7-day calendar slots for daily trends (honest gaps, no fake zeros for null)
const barSlots = computed<{ date: string; value: number | null }[]>(() => {
  const trend: OverviewTrendPoint[] = result.value?.dailyTrend ?? []
  if (!trend.length) return []
  if (result.value?.trendKind === 'monthly') return trend.slice(-6)
  const latest = trend.at(-1)?.date
  if (!latest) return []
  const byDate = new Map(trend.map(point => [point.date, point.value]))
  const [y, m, d] = latest.split('-').map(Number)
  if (!y || !m || !d) return trend.slice(-7)
  // Stay within current month (1..6th only shows existing days, never invents prior month fetches)
  const startDay = Math.max(1, d - 6)
  const slots: { date: string; value: number | null }[] = []
  for (let day = startDay; day <= d; day++) {
    const key = `${y}-${String(m).padStart(2, '0')}-${String(day).padStart(2, '0')}`
    slots.push({ date: key, value: byDate.has(key) ? (byDate.get(key) ?? null) : null })
  }
  return slots
})

const scaleMax = computed(() => {
  if (props.row.line.type === 'cutting' && props.maxDaily > 0) return props.maxDaily
  const values = barSlots.value.map(slot => slot.value).filter((v): v is number => v !== null && v > 0)
  return values.length ? Math.max(...values) : 0
})

function barHeight(value: number | null) {
  if (value === null || value <= 0 || scaleMax.value <= 0) return '12%'
  return `${Math.max(14, Math.round((value / scaleMax.value) * 100))}%`
}

function slotTooltip(slot: { date: string; value: number | null }) {
  const label = slot.date.length === 10 ? slot.date.slice(5) : slot.date
  if (slot.value === null) return `${label} · 无数据`
  return `${label} · ${slot.value.toLocaleString('zh-CN', { maximumFractionDigits: 1 })} 米`
}

const status = computed(() => {
  const { row } = props
  if (pending.value || (row.error && !result.value)) return null
  if (row.loading) return { text: '正在更新', severity: 'info' } as const
  if (result.value?.refreshing && result.value.refreshFailed && !row.error) return { text: '正在重试', severity: 'warning' } as const
  if (row.error || result.value?.refreshFailed) return { text: '刷新失败', severity: 'error' } as const
  if (result.value?.refreshing) return { text: '后台更新中', severity: 'info' } as const
  if (result.value?.stale) return { text: '历史待更新', severity: 'warning' } as const
  return null
})
</script>

<template>
  <Card
    class="overview-card min-h-[196px] min-w-0 justify-between gap-3.5 p-4"
    :class="{ 'is-clickable': !pending && !(row.error && !result), 'is-error': !!(row.error && !result) }"
    :style="{ '--line-tint': accentVars.tint, '--line-text': accentVars.text, '--line-soft': accentVars.soft }"
    :aria-busy="row.loading || !!pending"
    role="article"
    :aria-label="row.line.name"
  >
    <!-- Header -->
    <header class="flex items-center justify-between gap-2">
      <div class="flex min-w-0 items-center gap-2.5">
        <span class="overview-icon flex size-8 shrink-0 items-center justify-center rounded-lg"
          :class="{ 'is-err': !!(row.error && !result) }">
          <AppIcon :name="productionLineIcon(row.line.type)" :size="16" tone="current" />
        </span>
        <div class="min-w-0">
          <h4 class="truncate text-sm font-semibold leading-5 text-foreground">{{ row.line.name }}</h4>
          <p v-if="status" role="status" class="truncate text-xs leading-4" :style="{ color: status.severity === 'error' ? 'var(--home-err-text)' : status.severity === 'warning' ? 'var(--home-weld-text)' : 'var(--home-cut-text)' }">
            {{ status.text }}
          </p>
        </div>
      </div>

      <div class="flex shrink-0 items-center gap-1.5">
        <span v-if="showDemoBadge && result?.demo" class="rounded px-1.5 py-0.5 text-xs font-medium"
          style="background:var(--home-weld-soft);color:var(--home-weld-text)">演示数据</span>
        <button
          type="button"
          data-slot="card-action"
          class="overview-enter inline-flex size-6 items-center justify-center rounded-md border-0 bg-transparent p-0 text-muted-foreground outline-none disabled:opacity-50"
          :disabled="switching"
          :aria-label="`进入产线：${row.line.name}`"
          @click="$emit('enter')"
        >
          <ArrowUpRight class="overview-arrow size-4" />
        </button>
      </div>
    </header>

    <!-- Body: loading skeleton / error / disabled / empty / real data -->
    <template v-if="pending">
      <div class="space-y-2.5" role="status">
        <span class="sr-only">{{ row.preparing || row.data?.preparing ? '生产数据准备中…' : '正在读取本月生产数据…' }}</span>
        <Skeleton class="h-7 w-28" aria-hidden="true" />
        <Skeleton class="h-7 w-full" aria-hidden="true" />
      </div>
      <div class="flex items-center justify-between border-t border-border/70 pt-2.5" aria-hidden="true">
        <Skeleton class="h-3.5 w-24" />
        <Skeleton class="h-3.5 w-10" />
      </div>
    </template>

    <template v-else-if="row.line.enabled && row.error && !result">
      <div class="space-y-1 text-xs" role="alert">
        <div class="font-medium" style="color:var(--home-err-text)">生产数据读取失败</div>
        <div class="text-muted-foreground">当前无可用结果</div>
      </div>
      <footer class="flex items-center justify-between border-t border-border/70 px-0 pb-0 pt-2.5 text-xs">
        <span class="text-muted-foreground">—</span>
        <Button size="xs" variant="outline" class="relative z-10" :aria-label="`重试读取：${row.line.name}`" @click="$emit('retry')">重试</Button>
      </footer>
    </template>

    <template v-else-if="!row.line.enabled">
      <div class="space-y-1 text-xs">
        <span class="inline-flex rounded-full px-2 py-0.5 font-medium" role="status"
          style="background:var(--home-prof-soft);color:var(--home-prof-text)">
          {{ row.line.type === 'profile_cutting' ? '数据源未连接' : '产线未启用' }}
        </span>
        <p class="pt-1 text-muted-foreground">连接数据源后展示本月汇总与趋势</p>
      </div>
      <footer class="flex items-center justify-between border-t border-border/70 px-0 pb-0 pt-2.5 text-xs text-muted-foreground">
        <span>—</span>
        <span>进入报表 →</span>
      </footer>
    </template>

    <template v-else-if="row.line.enabled && result && result.empty">
      <div class="space-y-1">
        <div class="text-lg font-medium text-muted-foreground">暂无记录</div>
        <div class="text-xs text-muted-foreground">本月尚未产生作业数据</div>
      </div>
      <footer class="flex items-center justify-between gap-2 border-t border-border/70 px-0 pb-0 pt-2.5 text-xs tabular-nums text-muted-foreground">
        <span class="truncate">
          <template v-for="(metric, idx) in secondaryMetrics" :key="metric.title">
            <span v-if="idx > 0"> · </span>
            <span :aria-label="`${metric.title}：${formatMetric(metric.value, metric.precision)}${metric.value === null ? '' : ' ' + metric.unit}`">
              {{ formatMetric(metric.value, metric.precision) }}{{ metric.value === null ? '' : ` ${metric.unit}` }}
            </span>
          </template>
        </span>
        <span class="shrink-0" :title="formatChineseDateTime(result.dataAsOf || result.calculatedAt, '未知', result.timezone || 'Asia/Shanghai')">
          {{ formatShortTime(result.dataAsOf || result.calculatedAt, result.timezone) }}
        </span>
      </footer>
    </template>

    <template v-else-if="row.line.enabled && result">
      <div class="space-y-2.5">
        <div
          v-if="primaryMetric"
          class="flex items-baseline gap-1.5 tabular-nums"
          :aria-label="`${primaryMetric.title}：${formatMetric(primaryMetric.value, primaryMetric.precision)}${primaryMetric.value === null ? '' : ' ' + primaryMetric.unit}`"
        >
          <span class="text-2xl font-semibold leading-tight tracking-tight" :class="{ 'text-base text-muted-foreground': primaryMetric.value === null }">
            {{ formatMetric(primaryMetric.value, primaryMetric.precision) }}
          </span>
          <span v-if="primaryMetric.value !== null" class="text-xs text-muted-foreground">{{ primaryMetric.unit }}</span>
        </div>

        <!-- 7-day shared-scale pulse bars (monthly for profile cutting) -->
        <div
          v-if="barSlots.length"
          class="flex h-7 items-end gap-1"
          role="img"
          :aria-label="`${row.line.name}${result.trendKind === 'monthly' ? '近期月度' : '近 7 日'}趋势`"
        >
          <span
            v-for="(slot, idx) in barSlots"
            :key="slot.date"
            class="flex-1 rounded-[3px] transition-opacity"
            :title="slotTooltip(slot)"
            :style="{
              height: barHeight(slot.value),
              background: slot.value !== null && slot.value > 0 ? 'var(--line-tint)' : 'var(--border)',
              opacity: slot.value !== null && slot.value > 0 ? (idx === barSlots.length - 1 ? 1 : 0.36 + (idx / barSlots.length) * 0.44) : 0.55,
            }"
          />
        </div>
      </div>

      <footer class="flex items-center justify-between gap-2 border-t border-border/70 px-0 pb-0 pt-2.5 text-xs tabular-nums">
        <span class="truncate text-muted-foreground">
          <template v-for="(metric, idx) in secondaryMetrics" :key="metric.title">
            <span v-if="idx > 0"> · </span>
            <span :aria-label="`${metric.title}：${formatMetric(metric.value, metric.precision)}${metric.value === null ? '' : ' ' + metric.unit}`">
              {{ formatMetric(metric.value, metric.precision) }}{{ metric.value === null ? '' : ` ${metric.unit}` }}
            </span>
          </template>
        </span>
        <div class="flex shrink-0 items-center gap-1.5">
          <Button
            v-if="!row.loading && (row.error || result.refreshFailed)"
            size="xs"
            variant="outline"
            class="relative z-10"
            :aria-label="`重试读取：${row.line.name}`"
            @click="$emit('retry')"
          >重试</Button>
          <span
            v-else
            class="text-muted-foreground"
            :title="`数据截至 ${formatChineseDateTime(result.dataAsOf || result.calculatedAt, '未知', result.timezone || 'Asia/Shanghai')}`"
          >
            {{ formatShortTime(result.dataAsOf || result.calculatedAt, result.timezone) }}
          </span>
        </div>
      </footer>
    </template>

    <template v-else>
      <p class="text-xs text-muted-foreground" role="status">尚未读取生产数据</p>
      <footer class="border-t border-border/70 px-0 pb-0 pt-2.5 text-xs text-muted-foreground">—</footer>
    </template>
  </Card>
</template>

<style scoped>
.overview-card {
  position: relative;
  box-shadow: var(--surface-shadow);
  transition: transform 160ms var(--ease-arrive), box-shadow 160ms var(--ease-arrive), border-color 160ms ease;
}
.overview-card.is-error {
  border-color: color-mix(in srgb, var(--home-err) 35%, var(--border));
}
.overview-card.is-clickable:has(.overview-enter:is(:hover, :focus-visible)) {
  border-color: color-mix(in srgb, var(--line-tint) 42%, var(--border));
  box-shadow: var(--surface-raised);
}
@media (prefers-reduced-motion: no-preference) {
  .overview-card.is-clickable:has(.overview-enter:is(:hover, :focus-visible)) {
    transform: translateY(-2px);
  }
  .overview-card.is-clickable:has(.overview-enter:is(:hover, :focus-visible)) .overview-arrow {
    transform: translate(1.5px, -1.5px);
    color: var(--line-text);
  }
}
.overview-icon {
  background: var(--line-soft);
  color: var(--line-text);
}
.overview-icon.is-err {
  background: var(--home-err-soft);
  color: var(--home-err-text);
}
.overview-enter::after {
  content: "";
  position: absolute;
  inset: 0;
  border-radius: var(--radius-xl);
}
.overview-arrow {
  transition: transform 160ms ease, color 160ms ease;
}
</style>
