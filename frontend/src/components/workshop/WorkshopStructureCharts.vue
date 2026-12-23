<script setup lang="ts">
import { computed, ref } from 'vue'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import type { DistributionItem, TopCutTask } from '@/types/reports'

const props = defineProps<{
  total: number
  durationDistribution?: DistributionItem[]
  statusDistribution?: DistributionItem[]
  topCutLengthTasks?: TopCutTask[]
  loading?: boolean
}>()

const durationColors = [
  'var(--ws-sky)',
  'var(--ws-teal)',
  'var(--ws-teal-top)',
  'var(--ws-amber)',
  'var(--ws-slate)',
]

const hoveredDuration = ref('')
const durationItems = computed(() => (props.durationDistribution ?? []).filter(item => Number(item.count) > 0))
const durationSlices = computed(() => {
  let offset = 0
  return durationItems.value.map((item, index) => {
    const slice = {
      ...item, offset,
      color: item.key === 'unknown' ? 'var(--ws-slate)' : durationColors[index % durationColors.length],
      description: `${item.label} · ${item.count} 项 · 占比 ${percent(item.count, props.total)}`,
    }
    offset += item.count
    return slice
  })
})

const topItems = computed(() => props.topCutLengthTasks ?? [])
const maxTop = computed(() => Math.max(...topItems.value.map(item => Number(item.cut_length_m)), 1))

function percent(count: number, total: number) {
  return total ? `${((Number(count) / total) * 100).toFixed(1)}%` : '0.0%'
}

function barWidth(value: number, max: number) {
  if (!Number.isFinite(value) || value <= 0 || max <= 0) return '0%'
  return `${Math.min(100, Math.round((value / max) * 100))}%`
}

function formatLen(value: unknown) {
  if (value == null) return '--'
  return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
}
</script>

<template>
  <section class="ws-struct" aria-labelledby="workshop-structure-title">
    <h2 id="workshop-structure-title" class="sr-only">任务结构概览</h2>
    <div v-if="loading && !total" class="ws-struct-state" role="status">正在统计任务结构…</div>
    <div v-else-if="!total" class="ws-struct-state">当前筛选范围暂无可统计任务</div>
    <div v-else class="ws-struct-grid">
      <TooltipProvider :delay-duration="100" disable-hoverable-content>
        <article class="ws-card">
          <header class="ws-card-head">
            <div class="ws-card-title">
              <h3>任务时长分布</h3>
              <span class="ws-card-count">{{ total }} 项</span>
            </div>
          </header>
          <div v-if="durationSlices.length" class="ws-duration">
            <Tooltip>
              <TooltipTrigger as="div" class="ws-donut" @pointerleave="hoveredDuration = ''">
                <svg viewBox="0 0 132 132" role="img" :aria-label="`任务时长分布，共 ${total} 项`">
                  <circle
                    v-for="item in durationSlices" :key="item.key"
                    cx="66" cy="66" r="54" fill="none" stroke-width="16" transform="rotate(-90 66 66)"
                    :pathLength="total" :stroke="item.color" :stroke-dasharray="`${item.count} ${total}`"
                    :stroke-dashoffset="-item.offset"
                    @pointerenter="hoveredDuration = item.description" @pointerleave="hoveredDuration = ''"
                  />
                  <text x="66" y="65" text-anchor="middle" class="ws-donut-total">{{ total }}</text>
                  <text x="66" y="83" text-anchor="middle" class="ws-donut-label">任务数</text>
                </svg>
              </TooltipTrigger>
              <TooltipContent class="tabular-nums">{{ hoveredDuration || `共 ${total} 项任务` }}</TooltipContent>
            </Tooltip>
            <div class="ws-dist-list" aria-label="任务时长分布明细">
              <Tooltip v-for="item in durationSlices" :key="item.key">
                <TooltipTrigger as="div" class="ws-dist-row" tabindex="0">
                  <i class="size-2 rounded-full" :style="{ background: item.color }" />
                  <span class="ws-dist-lbl">{{ item.label }}</span>
                  <span class="ws-dist-num">
                    <strong>{{ item.count }}</strong> 项
                    <small>{{ percent(item.count, total) }}</small>
                  </span>
                </TooltipTrigger>
                <TooltipContent class="tabular-nums">{{ item.description }}</TooltipContent>
              </Tooltip>
            </div>
          </div>
          <div v-else class="ws-empty">暂无时长分布数据</div>
        </article>

        <article class="ws-card">
          <header class="ws-card-head">
            <div class="ws-card-title">
              <h3>切割长度前五名</h3>
              <span class="ws-card-count">单位：米</span>
            </div>
          </header>
          <div v-if="topItems.length" class="ws-top-list" aria-label="切割长度前五名明细">
            <Tooltip v-for="(item, index) in topItems" :key="item.task_id">
              <TooltipTrigger as="div" class="ws-top-row" tabindex="0">
                <span class="ws-top-rank" :class="{ first: index === 0 }">{{ index + 1 }}</span>
                <span class="ws-top-prog">{{ item.program_no || item.task_id }}</span>
                <div class="ws-top-bar">
                  <i :style="{ width: barWidth(Number(item.cut_length_m), maxTop) }" />
                </div>
                <span class="ws-top-val">{{ formatLen(item.cut_length_m) }}<small>m</small></span>
              </TooltipTrigger>
              <TooltipContent class="max-w-sm break-all tabular-nums">
                {{ item.program_no || item.task_id }} · 切割长度 {{ formatLen(item.cut_length_m) }} 米
              </TooltipContent>
            </Tooltip>
          </div>
          <div v-else class="ws-empty">当前任务暂无有效切割长度</div>
        </article>
      </TooltipProvider>
    </div>
  </section>
</template>

<style scoped>
.ws-struct {
  --ws-card: light-dark(#ffffff, #1c1c1f);
  --ws-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --ws-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --ws-fg: light-dark(#111827, #f3f3f5);
  --ws-fg-2: light-dark(#374151, #d4d4d8);
  --ws-fg-3: light-dark(#525866, #9ca3af);
  --ws-teal: light-dark(#0d9488, #2dd4bf);
  --ws-teal-top: light-dark(#14b8a6, #5eead4);
  --ws-teal-text: light-dark(#0f766e, #5eead4);
  --ws-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --ws-amber: light-dark(#d97706, #f59e0b);
  --ws-sky: light-dark(#0ea5e9, #38bdf8);
  --ws-slate: light-dark(#6b7280, #9ca3af);
  --ws-shadow-sm: light-dark(0 1px 2px rgb(15 23 42 / .025), 0 1px 2px rgb(0 0 0 / .26));

  min-width: 0;
  font-variant-numeric: tabular-nums lining-nums;
}

.ws-struct-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.ws-card, .ws-struct-state {
  min-width: 0;
  background: var(--ws-card);
  border: 1px solid var(--ws-border);
  border-radius: 14px;
  box-shadow: var(--ws-shadow-sm);
  overflow: hidden;
}
.ws-struct-state { min-height: 120px; display: grid; place-items: center; color: var(--ws-fg-3); font-size: 13px; }
.ws-card-head { padding: 13px 18px; border-bottom: 1px solid var(--ws-border); display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.ws-card-title { display: flex; align-items: center; gap: 10px; }
.ws-card-head h3 { margin: 0; font-size: 15px; font-weight: 650; letter-spacing: -0.01em; color: var(--ws-fg); }
.ws-card-count { font-size: 12.5px; color: var(--ws-fg-3); font-weight: 500; }

.ws-duration { display: flex; align-items: center; justify-content: space-evenly; gap: 16px; padding: 14px 18px; }
.ws-donut { width: min(36%, 150px); flex: none; }
.ws-donut circle:hover { stroke-width: 18; }
.ws-donut-total { font-size: 22px; font-weight: 700; fill: var(--ws-fg); }
.ws-donut-label { font-size: 11px; fill: var(--ws-fg-3); }
.ws-dist-list { flex: 1; max-width: 310px; display: grid; gap: 11px; }
.ws-dist-row { display: grid; grid-template-columns: auto 1fr auto; align-items: center; gap: 8px; font-size: 13px; }
.ws-dist-lbl { color: var(--ws-fg-2); font-weight: 500; white-space: nowrap; }
.ws-dist-num { text-align: right; white-space: nowrap; }
.ws-dist-num strong { color: var(--ws-fg); font-weight: 650; }
.ws-dist-num small { color: var(--ws-fg-3); font-size: 12px; display: inline-block; min-width: 54px; }

.ws-top-list { padding: 12px 18px 14px; display: flex; flex-direction: column; gap: 2px; }
.ws-top-row { display: grid; grid-template-columns: 26px minmax(0, 1.4fr) minmax(70px, 1fr) 82px; align-items: center; gap: 10px; height: 32px; font-size: 13px; }
.ws-top-rank {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--ws-slot);
  color: var(--ws-fg-3);
  font-size: 12px;
  font-weight: 600;
  display: grid;
  place-items: center;
}
.ws-top-rank.first { background: var(--ws-teal-soft); color: var(--ws-teal-text); }
.ws-top-prog { font-weight: 500; color: var(--ws-fg); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ws-top-bar { height: 6px; border-radius: 99px; background: var(--ws-slot); overflow: hidden; }
.ws-top-bar i { display: block; height: 100%; border-radius: 99px; background: linear-gradient(90deg, var(--ws-teal), var(--ws-teal-top)); }
.ws-top-val { text-align: right; color: var(--ws-fg); font-weight: 650; white-space: nowrap; }
.ws-top-val small { font-size: 12px; color: var(--ws-fg-3); font-weight: 400; margin-left: 2px; }

@container admin-main (min-width: 1520px) {
  .ws-struct-grid { gap: 18px; }
  .ws-card-head { padding: 15px 22px; }
  .ws-duration { padding: 18px 22px; }
  .ws-dist-list { gap: 14px; }
  .ws-dist-row { font-size: 13.5px; }
  .ws-donut { width: min(36%, 170px); }
  .ws-top-list { padding: 16px 22px 18px; gap: 4px; }
  .ws-top-row { height: 36px; font-size: 13.5px; }
}

.ws-empty { min-height: 120px; display: grid; place-items: center; padding: 20px; color: var(--ws-fg-3); font-size: 13px; }

@media (max-width: 1080px) {
  .ws-struct-grid { grid-template-columns: 1fr; }
}
</style>
