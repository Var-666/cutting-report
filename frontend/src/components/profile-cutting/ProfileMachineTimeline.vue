<script setup lang="ts">
import { computed, ref, shallowRef, useId, watch } from 'vue'
import type { ProfileCuttingReport } from '@/api/generated/types.gen'
import { machineTime } from '@/utils/profileCuttingChart'

const props = withDefaults(defineProps<{ report: ProfileCuttingReport; embedded?: boolean }>(), { embedded: false })
const totals = computed(() => props.report.summary.activity)
const activeState = ref<number | null>(null)
const clipPrefix = useId()
type State = typeof states[number]
type Interval = { device: string; start: number; end: number; state: State }
const hovered = shallowRef<Interval | null>(null)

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

// 采样时间是北京时间。日历设备秒数会随设备数累加，不能用来确定横轴终点。
const midnight = computed(() => Date.parse(`${props.report.start}T00:00:00+08:00`))
const daySeconds = 24 * 3600
function elapsed(stamp: string) {
  return (Date.parse(`${stamp}+08:00`) - midnight.value) / 1000
}

const statesByCode = new Map<number, State>(states.map(state => [state.code, state]))
const timeline = computed(() => {
  const groups = new Map<string, Interval[]>()
  const asOf = Date.parse(props.report.meta.report_data.data_as_of)
  let axis = (asOf - midnight.value) / 1000
  if (isSingleDay.value) {
    // The source orders non-overlapping spans by device and start time.
    for (const span of props.report.timeline) {
      const state = statesByCode.get(span.state)
      if (!state) continue
      const start = Math.max(0, elapsed(span.start))
      const end = Math.min(daySeconds, elapsed(span.end))
      if (end <= start) continue
      // The source may have advanced since the snapshot query began.
      axis = Math.max(axis, end)
      const intervals = groups.get(span.device) ?? []
      intervals.push({ device: span.device, start, end, state })
      groups.set(span.device, intervals)
    }
  }
  return { groups, end: Math.min(daySeconds, axis) }
})
const axisEnd = computed(() => timeline.value.end)

function position(seconds: number) {
  return seconds / axisEnd.value * 100
}

const ticks = computed(() => {
  const end = axisEnd.value
  const step = [60, 300, 600, 900, 1800, 3600].find(size => end <= size * 12) ?? 7200
  const points = [0]
  for (let time = step; time < end * 0.92; time += step) points.push(time)
  points.push(end)
  return points.map((time, index) => ({
    left: position(time),
    label: machineTime(Math.floor(time)).slice(0, end < 60 ? 8 : 5),
    major: index % 2 === 0 || time === end,
  }))
})
const guides = computed(() => ticks.value.slice(1, -1).filter(tick => tick.major))

// One clip per state keeps the DOM small. Separate subpaths preserve gaps.
const tracks = computed(() => Array.from(timeline.value.groups, ([device, intervals], index) => {
  const paths = new Map<State, string[]>()
  for (const { start, end, state } of intervals) {
    const left = start / axisEnd.value
    const right = end / axisEnd.value
    const path = paths.get(state) ?? []
    path.push(`M${left} 0H${right}V1H${left}Z`)
    paths.set(state, path)
  }
  const layers = Array.from(paths, ([state, path]) => ({
    id: `${clipPrefix}-${index}-${state.code}`, state, path: path.join(''),
  }))
  return { device, intervals, layers }
}))

const needle = computed(() => {
  const raw = props.report.last_sample
  if (!isSingleDay.value || !raw || !raw.startsWith(props.report.start)) return null
  const time = elapsed(raw)
  if (time < 0 || Math.floor(time) > Math.floor(axisEnd.value)) return null
  return { left: Math.min(100, position(time)), label: raw.slice(11, 16) }
})

function inspect(event: MouseEvent, intervals: Interval[]) {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const time = (event.clientX - box.left) / box.width * axisEnd.value
  let low = 0
  let high = intervals.length
  while (low < high) {
    const mid = (low + high) >>> 1
    if (intervals[mid].end <= time) low = mid + 1
    else high = mid
  }
  const match = intervals.at(low)
  if (!match || time < match.start) return clearHover()
  activeState.value = match.state.code
  hovered.value = match
}

const tip = computed(() => {
  const span = hovered.value
  if (!span) return null
  const { start, end, state } = span
  const seconds = end - start
  const observed = totals.value.observed_seconds
  return {
    state, span,
    range: `${machineTime(Math.floor(start))} – ${machineTime(Math.floor(end))}`,
    duration: seconds < 1 ? '<1 秒' : machineTime(seconds),
    pct: observed > 0 ? `${(100 * seconds / observed).toFixed(1)}%` : '',
    left: Math.min(84, Math.max(16, position((start + end) / 2))),
  }
})

function clearHover() {
  activeState.value = null
  hovered.value = null
}
watch(timeline, clearHover)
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

      <template v-if="tracks.length">
        <div v-for="{ device, intervals, layers } in tracks" :key="device" class="pc-tl-stage">
          <span v-if="tracks.length > 1" class="pc-tl-device">设备 {{ device }}</span>
          <template v-if="needle">
            <span class="pc-tl-needle-pill" :style="{ left: `clamp(30px, ${needle.left}%, 100% - 30px)` }">{{ needle.label }}</span>
            <div class="pc-tl-needle" :style="{ left: `clamp(5px, ${needle.left}%, 100% - 5px)` }" :title="`最后采集 ${needle.label}`" />
          </template>
          <div v-if="tip && tip.span.device === device" class="pc-tl-tip" :style="{ left: `${tip.left}%` }">
            <i :style="{ background: tip.state.dot }" aria-hidden="true" />
            <b>{{ tip.state.label }}</b>
            <span class="m">{{ tip.range }}</span>
            <span>{{ tip.duration }}<template v-if="tip.pct"> · {{ tip.pct }}</template></span>
          </div>
          <div class="pc-tl-shell">
            <div class="pc-tl-track" role="img" @mousemove="inspect($event, intervals)" @mouseleave="clearHover"
               :aria-label="`设备 ${device} 00:00 至 ${ticks[ticks.length - 1].label} 状态，斜纹为无有效采集区间`">
              <span v-for="g in guides" :key="g.left" class="pc-tl-guide" :style="{ left: `${g.left}%` }" aria-hidden="true" />
              <svg width="0" height="0" aria-hidden="true">
                <defs>
                  <clipPath v-for="layer in layers" :id="layer.id" :key="layer.id" clipPathUnits="objectBoundingBox">
                    <path :d="layer.path" />
                  </clipPath>
                </defs>
              </svg>
              <div
                v-for="{ id, state } in layers"
                :key="id"
                class="pc-tl-seg"
                :class="{ 'is-dim': activeState !== null && activeState !== state.code, 'is-hot': activeState === state.code }"
                :style="{ clipPath: `url(#${id})`, background: state.fill }"
              />
            </div>
          </div>
          <div class="pc-tl-ruler" aria-hidden="true">
            <span v-for="tick in ticks" :key="tick.left" class="pc-tl-tick" :class="{ major: tick.major }" :style="{ left: `${tick.left}%` }">
              {{ tick.label }}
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
  inset: 1px 0;
  pointer-events: none;
  z-index: 2;
}
.pc-tl-seg.is-dim { opacity: 0.18; }
.pc-tl-seg.is-hot { filter: brightness(1.07); }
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

.pc-tl-ruler { position: relative; height: 22px; margin: 6px 5px 0; }
.pc-tl-tick {
  position: absolute;
  transform: translateX(-50%);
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
.pc-tl-tick:first-child { transform: none; align-items: flex-start; }
.pc-tl-tick:last-child { transform: translateX(-100%); align-items: flex-end; }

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
