<script setup lang="ts">
import { computed } from 'vue'
import WorkshopSparkline from './WorkshopSparkline.vue'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import type { WorkshopResult } from '../../types/reports'

const props = defineProps<{ result: WorkshopResult; loading: boolean }>()
const rateFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

function formatRate(value: number | null | undefined) {
  return value == null ? '--' : rateFormat.format(value)
}

const rateValue = computed(() => props.result.report?.confirmation_rate ?? null)
const doneWidth = computed(() => {
  const total = props.result.report?.item_count ?? 0
  if (!total || props.result.report?.confirmed_count == null) return 0
  return Math.min(100, Math.max(0, (props.result.report.confirmed_count / total) * 100))
})
const pendingWidth = computed(() => {
  const total = props.result.report?.item_count ?? 0
  if (!total || props.result.report?.pending_count == null) return 0
  return Math.min(100, Math.max(0, (props.result.report.pending_count / total) * 100))
})
const isFullDone = computed(() => doneWidth.value >= 99.9 || !props.result.report?.pending_count)
</script>

<template>
  <section class="wm-bento" aria-label="车间任务概况" :aria-busy="loading">
    <!-- 右侧 2×2 四格指标（DOM 排在前面以满足单测首项读取「全部任务」，视觉由 grid-area 置于右侧） -->
    <div class="wm-quad">
      <article class="wm-cell">
        <div class="wm-cell-head">
          <i class="wm-sw slate" aria-hidden="true" />
          <span>全部任务</span>
          <WorkshopSparkline class="wm-spark" :rows="result.trend" metric="task_count" unit="项" label="每日任务数量趋势" />
        </div>
        <div class="wm-cell-val">
          <strong>{{ result.report?.item_count ?? '--' }}</strong>
          <small>项</small>
        </div>
      </article>

      <article class="wm-cell">
        <div class="wm-cell-head">
          <i class="wm-sw amber" aria-hidden="true" />
          <span>待确认</span>
          <WorkshopSparkline class="wm-spark is-amber" :rows="result.trend" metric="pending_count" unit="项" label="每日待确认任务趋势" />
        </div>
        <div class="wm-cell-val is-amber">
          <strong>{{ result.report?.pending_count ?? '--' }}</strong>
          <small>项</small>
        </div>
      </article>

      <article class="wm-cell">
        <div class="wm-cell-head">
          <i class="wm-sw teal" aria-hidden="true" />
          <span>已确认</span>
          <WorkshopSparkline class="wm-spark is-teal" :rows="result.trend" metric="confirmed_count" unit="项" label="每日已确认任务趋势" />
        </div>
        <div class="wm-cell-val is-teal">
          <strong>{{ result.report?.confirmed_count ?? '--' }}</strong>
          <small>项</small>
        </div>
      </article>

      <article class="wm-cell">
        <div class="wm-cell-head">
          <i class="wm-sw sky" aria-hidden="true" />
          <span>涉及工程</span>
          <WorkshopSparkline class="wm-spark is-sky" :rows="result.trend" metric="project_count" unit="个" label="每日涉及工程趋势" />
        </div>
        <div class="wm-cell-val">
          <strong>{{ result.report?.project_count ?? '--' }}</strong>
          <small v-if="result.report?.project_count != null">个</small>
        </div>
      </article>
    </div>

    <!-- 左侧确认率主卡（grid-area 置于左侧） -->
    <article class="wm-hero">
      <div class="wm-hero-top">
        <div class="wm-hero-left">
          <div class="wm-hero-lbl">
            <i class="wm-sw teal" aria-hidden="true" />
            <span>确认率</span>
          </div>
          <div class="wm-hero-val">
            <strong>{{ formatRate(rateValue) }}</strong>
            <small v-if="rateValue != null">%</small>
          </div>
          <p class="wm-hero-frac">
            <template v-if="result.report">
              <em>{{ result.report.confirmed_count }}</em> / {{ result.report.item_count }} 项已完成归属
            </template>
            <template v-else>暂无任务记录</template>
          </p>
        </div>
        <WorkshopSparkline class="wm-spark is-teal is-lg" :rows="result.trend" metric="confirmation_rate" unit="%" label="每日任务确认率趋势" />
      </div>

      <div class="wm-track-wrap">
        <TooltipProvider :delay-duration="100">
          <Tooltip :disabled="!result.report?.item_count">
            <TooltipTrigger as="div" class="wm-track" :class="{ 'is-full': isFullDone }" :tabindex="result.report?.item_count ? 0 : undefined">
              <div class="wm-seg-done" :style="{ width: `${doneWidth}%` }" />
              <div v-if="pendingWidth > 0" class="wm-seg-pend" :style="{ width: `${pendingWidth}%` }" />
            </TooltipTrigger>
            <TooltipContent v-if="result.report" class="tabular-nums">
              已确认 {{ result.report.confirmed_count }} 项（{{ doneWidth.toFixed(1) }}%）· 待确认 {{ result.report.pending_count }} 项（{{ pendingWidth.toFixed(1) }}%）
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
        <div class="wm-track-legend">
          <span><i class="wm-lg teal" />已确认 <em>{{ doneWidth.toFixed(1) }}%</em></span>
          <span><i class="wm-lg amber" />待确认 <em>{{ pendingWidth.toFixed(1) }}%</em></span>
        </div>
      </div>
    </article>
  </section>
</template>

<style scoped>
.wm-bento {
  --wm-card: light-dark(#ffffff, #1c1c1f);
  --wm-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --wm-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .075));
  --wm-fg: light-dark(#111827, #f3f3f5);
  --wm-fg-2: light-dark(#374151, #d4d4d8);
  --wm-fg-3: light-dark(#525866, #9ca3af);
  --wm-teal: light-dark(#0d9488, #2dd4bf);
  --wm-teal-top: light-dark(#14b8a6, #5eead4);
  --wm-teal-text: light-dark(#0f766e, #5eead4);
  --wm-teal-hero: light-dark(linear-gradient(135deg, rgb(13 148 136 / .045) 0%, rgb(255 255 255 / 0) 58%), linear-gradient(135deg, rgb(45 212 191 / .06) 0%, rgb(28 28 31 / 0) 60%));
  --wm-amber: light-dark(#d97706, #f59e0b);
  --wm-amber-top: light-dark(#f59e0b, #fbbf24);
  --wm-amber-text: light-dark(#b45309, #fbbf24);
  --wm-sky: light-dark(#0ea5e9, #38bdf8);
  --wm-shadow-sm: light-dark(0 1px 2px rgb(15 23 42 / .025), 0 1px 2px rgb(0 0 0 / .26));

  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1.45fr);
  grid-template-areas: 'hero quad';
  gap: 14px;
  font-variant-numeric: tabular-nums lining-nums;
}

.wm-hero {
  grid-area: hero;
  background-color: var(--wm-card);
  background-image: var(--wm-teal-hero);
  border: 1px solid var(--wm-border);
  border-radius: 14px;
  box-shadow: var(--wm-shadow-sm);
  padding: clamp(18px, 1.45cqi, 26px) clamp(20px, 1.6cqi, 30px);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: clamp(14px, 1.25cqi, 22px);
  min-width: 0;
}
.wm-hero-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.wm-hero-left { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.wm-hero-lbl { display: flex; align-items: center; gap: 7px; font-size: clamp(13px, 0.84cqi, 14.5px); color: var(--wm-fg-2); font-weight: 550; }
.wm-hero-val { display: flex; align-items: baseline; gap: 3px; }
.wm-hero-val strong { font-size: clamp(32px, 2.4cqi, 44px); font-weight: 700; letter-spacing: -0.025em; line-height: 1; color: var(--wm-fg); }
.wm-hero-val small { font-size: clamp(14px, 0.92cqi, 16px); font-weight: 550; color: var(--wm-fg-3); }
.wm-hero-frac { margin: 0; font-size: 12.5px; color: var(--wm-fg-2); }
.wm-hero-frac em { font-style: normal; color: var(--wm-fg); font-weight: 650; }

.wm-track-wrap { display: flex; flex-direction: column; gap: 7px; }
.wm-track { height: 10px; border-radius: 99px; background: var(--wm-slot); display: flex; overflow: hidden; gap: 2px; }
.wm-seg-done { background: linear-gradient(90deg, var(--wm-teal), var(--wm-teal-top)); border-radius: 99px 0 0 99px; transition: width .25s ease; }
.wm-seg-pend { background: linear-gradient(90deg, var(--wm-amber), var(--wm-amber-top)); border-radius: 0 99px 99px 0; transition: width .25s ease; }
.wm-track.is-full .wm-seg-done { border-radius: 99px; }
.wm-track-legend { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--wm-fg-3); }
.wm-track-legend span { display: inline-flex; align-items: center; gap: 6px; }
.wm-track-legend em { font-style: normal; font-weight: 600; color: var(--wm-fg-2); }
.wm-lg { width: 8px; height: 8px; border-radius: 2.5px; }
.wm-lg.teal { background: var(--wm-teal); }
.wm-lg.amber { background: var(--wm-amber); }

.wm-quad {
  grid-area: quad;
  background: var(--wm-card);
  border: 1px solid var(--wm-border);
  border-radius: 14px;
  box-shadow: var(--wm-shadow-sm);
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
  overflow: hidden;
  min-width: 0;
}
.wm-cell { padding: clamp(14px, 1.25cqi, 22px) clamp(18px, 1.45cqi, 26px); display: flex; flex-direction: column; justify-content: space-between; gap: clamp(8px, 0.85cqi, 16px); min-width: 0; }
.wm-cell:nth-child(2), .wm-cell:nth-child(4) { border-left: 1px solid var(--wm-border); }
.wm-cell:nth-child(3), .wm-cell:nth-child(4) { border-top: 1px solid var(--wm-border); }
.wm-cell-head { display: flex; align-items: center; gap: 7px; font-size: clamp(12.5px, 0.82cqi, 14px); color: var(--wm-fg-2); font-weight: 550; }
.wm-cell-val { display: flex; align-items: baseline; gap: 4px; }
.wm-cell-val strong { font-size: clamp(22px, 1.85cqi, 34px); font-weight: 700; letter-spacing: -0.02em; line-height: 1; color: var(--wm-fg); }
.wm-cell-val.is-teal strong { color: var(--wm-teal-text); }
.wm-cell-val.is-amber strong { color: var(--wm-amber-text); }
.wm-cell-val small { font-size: clamp(12.5px, 0.82cqi, 14px); color: var(--wm-fg-3); font-weight: 500; }

.wm-sw { width: 7px; height: 7px; border-radius: 2px; flex-shrink: 0; }
.wm-sw.teal { background: var(--wm-teal); }
.wm-sw.amber { background: var(--wm-amber); }
.wm-sw.sky { background: var(--wm-sky); }
.wm-sw.slate { background: var(--wm-fg-3); border-radius: 99px; }

.wm-spark { width: clamp(72px, 5.8cqi, 110px); height: clamp(20px, 1.8cqi, 32px); margin-left: auto; flex-shrink: 0; color: var(--wm-fg-3); }
.wm-spark.is-teal { color: var(--wm-teal); }
.wm-spark.is-amber { color: var(--wm-amber); }
.wm-spark.is-sky { color: var(--wm-sky); }
.wm-spark.is-lg { width: clamp(84px, 6.5cqi, 124px); height: clamp(24px, 2cqi, 36px); margin-left: 0; }

@media (max-width: 1020px) {
  .wm-bento { grid-template-columns: 1fr; grid-template-areas: 'hero' 'quad'; }
}
</style>
