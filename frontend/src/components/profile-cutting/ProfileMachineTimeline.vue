<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProfileCuttingReport } from '@/api/generated/types.gen'
import { machineTime } from '@/utils/profileCuttingChart'

const props = withDefaults(defineProps<{ report: ProfileCuttingReport; embedded?: boolean }>(), { embedded: false })
const totals = computed(() => props.report.summary.activity)
const activeState = ref<number | null>(null)
const hoveredSeg = ref<{ label: string; color: string; range: string; duration: string; pct: string; left: number } | null>(null)

const states = [
  { code: 1, key: 'running', label: '自动运行', dot: 'var(--tl-teal)', fill: 'linear-gradient(180deg, var(--tl-teal), var(--tl-teal-bot))', striped: false },
  { code: 0, key: 'idle', label: '待机', dot: 'var(--tl-sky)', fill: 'linear-gradient(180deg, var(--tl-sky), var(--tl-sky-bot))', striped: false },
  { code: 2, key: 'paused', label: '暂停', dot: 'var(--tl-amber)', fill: 'linear-gradient(180deg, var(--tl-amber), var(--tl-amber-bot))', striped: false },
  { code: 3, key: 'alarm', label: '报警', dot: 'var(--tl-rose)', fill: 'linear-gradient(180deg, var(--tl-rose), var(--tl-rose-bot))', striped: false },
  { code: 4, key: 'stopped', label: '急停', dot: 'var(--tl-rose)', fill: 'repeating-linear-gradient(135deg, var(--tl-rose) 0 4px, var(--tl-rose-bot) 4px 8px)', striped: true },
  { code: 99, key: 'powered', label: '上电', dot: 'var(--tl-slate)', fill: 'var(--tl-slate)', striped: false },
] as const

const legendItems = computed(() => states
  .filter(s => s.code !== 4 || totals.value.stopped > 0)
  .map(s => {
    const secs = totals.value[s.key]
    const share = s.code === 99 || totals.value.observed_seconds <= 0
      ? ''
      : `${((secs / totals.value.observed_seconds) * 100).toFixed(1)}%`
    return { ...s, secs, text: machineTime(secs), share }
  }))

const uncoveredSeconds = computed(() => Math.max(0, totals.value.expected_seconds - totals.value.observed_seconds))

const isSingleDay = computed(() => props.report.start === props.report.end)

const tracks = computed(() => {
  const groups = new Map<string, { id: string; code: number; left: number; width: number; color: string; fill: string; label: string; range: string; duration: string; pct: string }[]>()
  const base = Date.parse(`${props.report.start}T00:00:00Z`)
  for (const span of props.report.timeline) {
    const state = states.find(item => item.code === span.state)
    if (!state) continue
    const segments = groups.get(span.device) ?? []
    const startMs = Date.parse(`${span.start}Z`) - base
    const endMs = Date.parse(`${span.end}Z`) - base
    const left = Math.max(0, Math.min(100, startMs / 864000))
    const rawWidth = Math.max(0, (endMs - startMs) / 864000)
    const width = Math.min(100 - left, Math.max(0.42, rawWidth))
    const secs = Math.max(0, Math.round((endMs - startMs) / 1000))
    const range = `${span.start.slice(11, 19)} – ${endMs === 86400000 ? '24:00:00' : span.end.slice(11, 19)}`
    const pct = totals.value.observed_seconds > 0 ? `${((secs / totals.value.observed_seconds) * 100).toFixed(1)}%` : ''
    segments.push({
      id: `${span.device}-${startMs}-${span.state}`,
      code: span.state,
      left,
      width,
      color: state.dot,
      fill: state.fill,
      label: state.label,
      range,
      duration: `${Math.max(1, Math.round(secs / 60))} 分`,
      pct,
    })
    groups.set(span.device, segments)
  }
  return groups
})

const needle = computed(() => {
  const raw = props.report.last_sample
  if (!isSingleDay.value || !raw || !raw.startsWith(props.report.start)) return null
  const timePart = raw.slice(11, 16)
  const [h, m] = timePart.split(':').map(Number)
  if (!Number.isFinite(h) || !Number.isFinite(m)) return null
  return { left: Math.max(0, Math.min(100, ((h * 60 + m) / 1440) * 100)), label: timePart }
})

const ticks = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24]
const guides = [4, 8, 12, 16, 20]

function enterSegment(seg: { label: string; color: string; range: string; duration: string; pct: string; left: number; width: number; code: number }) {
  activeState.value = seg.code
  hoveredSeg.value = {
    label: seg.label,
    color: seg.color,
    range: seg.range,
    duration: seg.duration,
    pct: seg.pct,
    left: Math.min(84, Math.max(16, seg.left + seg.width / 2)),
  }
}

function clearHover() {
  activeState.value = null
  hoveredSeg.value = null
}
</script>

<template>
  <component :is="embedded ? 'div' : 'section'" :class="embedded ? 'pc-tl-embed' : 'pc-tl-card'" aria-label="设备运行时间分布">
    <p v-if="totals.utilization === null" class="pc-tl-empty">
      {{ report.last_sample ? '采集记录缺少有效状态区间，无法计算时长。' : '所选区间暂无设备采集记录。' }}
    </p>

    <template v-else>
      <div class="pc-tl-legend-row">
        <div class="pc-tl-legend">
          <button
            v-for="item in legendItems"
            :key="item.code"
            type="button"
            class="pc-tl-chip"
            :class="{ 'is-active': activeState === item.code, 'is-dim': activeState !== null && activeState !== item.code }"
            @mouseenter="activeState = item.code"
            @mouseleave="activeState = null"
          >
            <i :style="{ background: item.fill }" aria-hidden="true" />
            <span class="lbl">{{ item.label }}</span>
            <b>{{ item.text }}</b>
            <em v-if="item.share">{{ item.share }}</em>
          </button>
        </div>
        <span v-if="uncoveredSeconds > 0" class="pc-tl-uncovered">
          <i aria-hidden="true" />未覆盖 {{ machineTime(uncoveredSeconds) }}
        </span>
      </div>

      <template v-if="tracks.size">
        <div v-for="[device, spans] in tracks" :key="device" class="pc-tl-stage">
          <span v-if="tracks.size > 1" class="pc-tl-device">设备 {{ device }}</span>
          <template v-if="needle">
            <span class="pc-tl-needle-pill" :style="{ left: `${needle.left.toFixed(2)}%` }">{{ needle.label }}</span>
            <div class="pc-tl-needle" :style="{ left: `${needle.left.toFixed(2)}%` }" :title="`最后采集 ${needle.label}`" />
          </template>
          <div v-if="hoveredSeg" class="pc-tl-tip" :style="{ left: `${hoveredSeg.left}%` }">
            <i :style="{ background: hoveredSeg.color }" aria-hidden="true" />
            <b>{{ hoveredSeg.label }}</b>
            <span class="m">{{ hoveredSeg.range }}</span>
            <span>{{ hoveredSeg.duration }}<template v-if="hoveredSeg.pct"> · {{ hoveredSeg.pct }}</template></span>
          </div>
          <div class="pc-tl-shell">
            <div class="pc-tl-track" role="img" :aria-label="`设备 ${device} 全天状态，斜纹为无有效采集区间`">
              <span v-for="g in guides" :key="g" class="pc-tl-guide" :style="{ left: `${(g / 24) * 100}%` }" aria-hidden="true" />
              <div
                v-for="seg in spans"
                :key="seg.id"
                class="pc-tl-seg"
                :class="{ 'is-dim': activeState !== null && activeState !== seg.code, 'is-hot': activeState === seg.code }"
                :style="{ left: `${seg.left.toFixed(2)}%`, width: `${seg.width.toFixed(2)}%`, background: seg.fill }"
                @mouseenter="enterSegment(seg)"
                @mouseleave="clearHover"
              />
            </div>
          </div>
          <div class="pc-tl-ruler" aria-hidden="true">
            <span v-for="hour in ticks" :key="hour" class="pc-tl-tick" :class="{ major: hour % 4 === 0 }">
              {{ String(hour).padStart(2, '0') }}:00
            </span>
          </div>
        </div>
      </template>

      <div class="pc-tl-meta-bar">
        <div class="pc-tl-meta-group">
          <span>有效采集 <b>{{ machineTime(totals.observed_seconds) }}</b></span>
          <span>已过日历 <b>{{ machineTime(totals.expected_seconds) }}</b></span>
          <span v-if="uncoveredSeconds > 0">未覆盖 <b>{{ machineTime(uncoveredSeconds) }}</b></span>
        </div>
      </div>
    </template>
  </component>
</template>

<style scoped>
.pc-tl-card, .pc-tl-embed {
  --tl-card: light-dark(#ffffff, #1c1c1f);
  --tl-muted: light-dark(#f9fafb, #222226);
  --tl-hover: light-dark(rgb(15 23 42 / .04), rgb(255 255 255 / .05));
  --tl-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .08));
  --tl-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .16));
  --tl-fg: light-dark(#111827, #f3f3f5);
  --tl-fg-2: light-dark(#374151, #d4d4d8);
  --tl-fg-3: light-dark(#64748b, #9ca3af);
  --tl-fg-4: light-dark(#94a3b8, #6b7280);
  --tl-teal: light-dark(#0d9488, #2dd4bf);
  --tl-teal-bot: light-dark(rgb(13 148 136 / .78), rgb(15 118 110 / .85));
  --tl-sky: light-dark(#0284c7, #38bdf8);
  --tl-sky-bot: light-dark(rgb(2 132 199 / .78), rgb(3 105 161 / .85));
  --tl-amber: light-dark(#d97706, #f59e0b);
  --tl-amber-bot: light-dark(rgb(217 119 6 / .80), rgb(180 83 9 / .85));
  --tl-rose: light-dark(#e11d48, #fb7185);
  --tl-rose-bot: light-dark(rgb(225 29 72 / .82), rgb(190 18 60 / .88));
  --tl-slate: light-dark(#64748b, #94a3b8);
  --tl-tooltip-bg: light-dark(rgba(17, 24, 39, 0.94), rgba(24, 24, 27, 0.96));

  padding: 15px 20px 14px;
  background: var(--tl-muted);
  display: grid;
  gap: 12px;
  min-width: 0;
  font-variant-numeric: tabular-nums lining-nums;
}
.pc-tl-card {
  border: 1px solid var(--tl-border);
  border-radius: 14px;
  background: var(--tl-card);
}
.pc-tl-empty { margin: 0; font-size: 12.5px; color: var(--tl-fg-3); }

.pc-tl-legend-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.pc-tl-legend { display: flex; flex-wrap: wrap; gap: 6px; }
.pc-tl-chip {
  appearance: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border-radius: 7px;
  background: var(--tl-card);
  border: 1px solid var(--tl-border);
  font: inherit;
  font-size: 11.5px;
  color: var(--tl-fg-2);
  white-space: nowrap;
  cursor: pointer;
  transition: border-color .14s ease, opacity .14s ease;
}
.pc-tl-chip:hover, .pc-tl-chip.is-active { border-color: var(--tl-border-strong); }
.pc-tl-chip.is-dim { opacity: 0.42; }
.pc-tl-chip i { width: 8px; height: 8px; border-radius: 2.5px; display: inline-block; flex: none; }
.pc-tl-chip .lbl { font-weight: 500; }
.pc-tl-chip b { color: var(--tl-fg); font-weight: 600; font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 11px; }
.pc-tl-chip em { font-style: normal; color: var(--tl-fg-4); font-size: 11px; }
.pc-tl-uncovered { display: inline-flex; align-items: center; gap: 6px; font-size: 11.5px; color: var(--tl-fg-3); white-space: nowrap; }
.pc-tl-uncovered i {
  width: 14px;
  height: 10px;
  border-radius: 3px;
  border: 1px solid var(--tl-border-strong);
  background: repeating-linear-gradient(-45deg, transparent 0 3px, var(--tl-border-strong) 3px 4px);
  display: inline-block;
}

.pc-tl-stage { --tl-shell-h: clamp(40px, 2.8cqi, 52px); position: relative; padding-top: 22px; }
.pc-tl-device { position: absolute; top: 0; left: 0; font-size: 11.5px; font-weight: 600; color: var(--tl-fg-2); }
.pc-tl-shell {
  position: relative;
  height: var(--tl-shell-h);
  padding: 4px;
  border-radius: 10px;
  background: var(--tl-card);
  border: 1px solid var(--tl-border);
  box-shadow: inset 0 1px 2px rgb(15 23 42 / .03);
}
.pc-tl-track {
  height: 100%;
  border-radius: 6px;
  background: repeating-linear-gradient(-45deg, transparent 0 5px, var(--tl-hover) 5px 7px);
  position: relative;
  overflow: hidden;
}
.pc-tl-guide { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--tl-border); pointer-events: none; z-index: 1; }
.pc-tl-seg {
  position: absolute;
  top: 1px;
  bottom: 1px;
  border-radius: 3.5px;
  cursor: pointer;
  z-index: 2;
  box-shadow: inset 0 1px 0 rgb(255 255 255 / .28), 0 0 0 1px var(--tl-card);
  transition: opacity .14s ease, filter .14s ease, transform .14s ease;
}
.pc-tl-seg.is-dim { opacity: 0.18; }
.pc-tl-seg.is-hot, .pc-tl-seg:hover {
  filter: brightness(1.07);
  z-index: 3;
  transform: scaleY(1.08);
  box-shadow: inset 0 1px 0 rgb(255 255 255 / .45), 0 2px 6px rgb(15 23 42 / .18);
}
.pc-tl-needle { position: absolute; top: 18px; height: calc(var(--tl-shell-h) + 8px); width: 1.5px; background: var(--tl-fg); z-index: 5; pointer-events: none; }
.pc-tl-needle-pill {
  position: absolute;
  top: -1px;
  transform: translateX(-50%);
  height: 18px;
  padding: 0 7px;
  border-radius: 99px;
  background: var(--tl-fg);
  color: var(--tl-card);
  font-size: 10.5px;
  font-weight: 650;
  font-family: ui-monospace, 'SF Mono', Menlo, monospace;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  pointer-events: none;
  z-index: 6;
}
.pc-tl-needle-pill::before { content: ''; width: 4.5px; height: 4.5px; border-radius: 99px; background: var(--tl-teal); }

.pc-tl-ruler { display: flex; justify-content: space-between; align-items: flex-start; margin-top: 6px; padding: 0 4px; }
.pc-tl-tick {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  line-height: 1;
  color: var(--tl-fg-4);
  font-family: ui-monospace, 'SF Mono', Menlo, monospace;
}
.pc-tl-tick::before { content: ''; width: 1px; height: 4px; background: var(--tl-border-strong); margin-top: 1px; }
.pc-tl-tick.major { color: var(--tl-fg-3); font-weight: 500; }
.pc-tl-tick.major::before { height: 7px; background: var(--tl-fg-4); margin-top: 0; }
.pc-tl-tick:first-child { align-items: flex-start; }
.pc-tl-tick:last-child { align-items: flex-end; }

.pc-tl-tip {
  position: absolute;
  top: calc(var(--tl-shell-h) + 28px);
  transform: translateX(-50%);
  background: var(--tl-tooltip-bg);
  color: #f8fafc;
  padding: 7px 11px;
  border-radius: 8px;
  font-size: 11.5px;
  white-space: nowrap;
  box-shadow: 0 8px 24px rgb(0 0 0 / .24);
  pointer-events: none;
  z-index: 12;
  display: flex;
  align-items: center;
  gap: 8px;
}
.pc-tl-tip i { width: 7px; height: 7px; border-radius: 2px; display: inline-block; flex: none; }
.pc-tl-tip b { color: #ffffff; font-weight: 650; }
.pc-tl-tip span.m { color: #cbd5e1; font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 11px; }

.pc-tl-meta-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-top: 8px;
  border-top: 1px solid var(--tl-border);
  font-size: 11.5px;
  color: var(--tl-fg-3);
}
.pc-tl-meta-group { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.pc-tl-meta-group b { color: var(--tl-fg-2); font-weight: 600; font-family: ui-monospace, 'SF Mono', Menlo, monospace; }
</style>
