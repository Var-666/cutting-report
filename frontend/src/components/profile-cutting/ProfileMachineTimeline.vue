<script setup lang="ts">
import { computed } from 'vue'
import type { ProfileCuttingReport } from '@/api/generated/types.gen'
import { formatChineseDateTime } from '@/utils/dateDisplay'
import { machineTime } from '@/utils/profileCuttingChart'

const props = defineProps<{ report: ProfileCuttingReport }>()
const totals = computed(() => props.report.summary.activity)
const states = [
  [1, 'running', '自动运行', 'success'],
  [0, 'idle', '待机', 'info'],
  [2, 'paused', '暂停', 'warning'],
  [3, 'alarm', '报警', 'error'],
  [4, 'stopped', '急停', 'error'],
  [99, 'powered', '上电', 'primary'],
] as const
const tracks = computed(() => {
  const groups = new Map<string, { start: number; end: number; color: string; label: string; striped: boolean }[]>()
  const base = Date.parse(props.report.start)
  for (const span of props.report.timeline) {
    const state = states.find(([code]) => code === span.state)
    if (!state) continue
    const segments = groups.get(span.device) ?? []
    const start = Date.parse(span.start + 'Z') - base
    const end = Date.parse(span.end + 'Z') - base
    const label = `${state[2]} · ${span.start.slice(11, 19)} – ${end === 86400000 ? '24:00:00' : span.end.slice(11, 19)}`
    segments.push({ start, end, color: state[3], striped: span.state === 4, label })
    groups.set(span.device, segments)
  }
  return groups
})
</script>

<template>
  <section class="panel machine" aria-label="设备运行时间分布">
    <header class="flex items-center justify-between flex-wrap gap-2">
      <h2>{{ report.start === report.end ? '设备运行时间轴' : '设备状态时长' }}</h2>
      <span v-if="report.last_sample">区间最后采集 {{ formatChineseDateTime(report.last_sample) }}</span>
    </header>
    <p v-if="totals.utilization === null">{{ report.last_sample ? '采集记录缺少有效状态区间，无法计算时长。' : '所选区间暂无设备采集记录。' }}</p>
    <template v-else>
      <div class="legend">
        <span v-for="[code, key, label, color] in states" :key="code">
          <i :class="{ striped: code === 4 }" :style="{ backgroundColor: 'rgb(var(--' + color + '-color))' }" />
          {{ label }} <b>{{ machineTime(totals[key]) }}</b>
        </span>
      </div>
      <div v-for="[device, spans] in tracks" :key="device">
        <span v-if="tracks.size > 1">设备 {{ device }}</span>
        <div class="track" role="img" :aria-label="'设备 ' + device + ' 全天状态，空白为无有效采集区间'">
          <i v-for="span in spans" :key="span.start" :title="span.label" :class="{ striped: span.striped }"
            :style="{ left: span.start / 864000 + '%', width: (span.end - span.start) / 864000 + '%', backgroundColor: 'rgb(var(--' + span.color + '-color))' }" />
        </div>
        <div class="flex items-center justify-between"><span v-for="hour in [0, 4, 8, 12, 16, 20, 24]" :key="hour">{{ hour }}:00</span></div>
      </div>
      <p>有效采集 {{ machineTime(totals.observed_seconds) }} · 已过日历时长 {{ machineTime(totals.expected_seconds) }}
        <template v-if="totals.expected_seconds > totals.observed_seconds"> · 未覆盖 {{ machineTime(totals.expected_seconds - totals.observed_seconds) }}，缺口不计入待机或稼动率。</template>
      </p>
    </template>
    <p v-if="totals.abnormal_parts || totals.unfinished_parts" role="status">
      异常完成 {{ totals.abnormal_parts }} 件，异常未完成 {{ totals.unfinished_parts }} 件。其中的异常记录可能已处理，各状态件数不可相加。
    </p>
  </section>
</template>

<style scoped>
.machine { display:grid; gap:var(--space-3); padding:var(--space-4); color:var(--text-color-2); font-size:var(--font-auxiliary); margin:0 }
.machine h2 { font-size:var(--font-section-title); color:var(--text-color-1) }
.machine p,.machine h2 { margin:0 }
.legend { display:flex; flex-wrap:wrap; gap:var(--space-3) var(--space-5); font-variant-numeric:tabular-nums }
.legend span { display:flex; align-items:center; gap:var(--space-2) }
.legend i { width:var(--space-3); height:var(--space-3); border-radius:var(--space-1) }
.track { height:var(--space-4); position:relative; overflow:hidden; background:var(--theme-hover-color); border-radius:var(--space-1); margin-bottom:var(--space-1) }
.track i { position:absolute; height:100% }
.striped { background-image:repeating-linear-gradient(135deg,transparent 0 var(--space-1),var(--paper) var(--space-1) var(--space-2)) }
</style>
