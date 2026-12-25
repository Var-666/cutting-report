<script setup lang="ts">
import { computed } from 'vue'
import { Button } from '@/components/ui/button'
import { formatSeconds } from '@/utils/dateDisplay'
import { clock, type MarkingTask } from './report'

const props = defineProps<{ tasks: MarkingTask[]; selected: number; label: string }>()
const emit = defineEmits<{ hover: [index: number]; select: [index: number] }>()
const axis = computed(() => {
  const start = Math.floor(Math.min(...props.tasks.map(t => t.start)) / 3600)
  const end = Math.ceil(Math.max(...props.tasks.map(t => t.end)) / 3600)
  const count = Math.max(end - start, 1)
  const step = Math.ceil(count / 12)
  const ticks = Array.from({ length: Math.floor(count / step) + 1 }, (_, i) => {
    const stamp = (start + i * step) * 3600
    return count >= 24 ? clock(stamp, true) + ' ' + clock(stamp) : clock(stamp)
  })
  const position = (s: number) => ((s / 3600 - start) * 100 / count)
  return {
    ticks, grid: 100 * step / count + '%',
    bars: props.tasks.map(t => ({
      task: t, left: position(t.start), right: position(t.end),
    })),
  }
})
</script>

<template>
  <div class="chart">
    <div class="gantt" :style="{ '--step': axis.grid }">
      <div class="axis">
        <h2>任务加工时间轴<span v-if="label">{{ label }}</span></h2>
        <div class="scale"><span v-for="(tick, i) in axis.ticks" :key="tick" :style="{ left: 'calc(var(--step) * ' + i + ')' }">{{ tick }}</span></div>
        <span>加工时间</span>
      </div>
      <Button variant="ghost"
        v-for="({ task, left, right }, i) in axis.bars" :key="i" data-slot="mark-control" class="track gap-0 p-0 font-normal hover:bg-transparent dark:hover:bg-transparent"
        :class="{ selected: selected === i }" @click="emit('select', i)" @mouseenter="emit('hover', i)" @mouseleave="emit('hover', -1)"
      >
        <b :title="task.program">{{ task.program }}</b>
        <span class="plot" :style="{ '--start': left + '%', '--end': right + '%' }">
          <i class="interval" />
          <span class="clock" :class="{ before: right > 80 }">{{ clock(task.start) }} – {{ clock(task.end) }}</span>
        </span>
        <span class="duration">{{ formatSeconds(task.seconds) }}</span>
      </Button>
    </div>
  </div>
</template>

<style scoped>
.chart h2 { font-size: 14px; font-weight: 650; color: var(--pp-fg); }
.chart h2 span { display: block; font-size: 11px; font-weight: 400; color: var(--pp-fg-3); }
.chart { padding: 7px 20px 10px; }
.axis,.track{display:grid;align-items:center;grid-template-columns:130px 1fr 106px;width:100%;text-align:left}
.axis{font-size:11.5px;color:var(--pp-fg-3);min-height:30px}
.track{color:var(--pp-fg-2);font-size:12.5px;cursor:pointer;border-radius:6px;height:clamp(25px,2.1cqi,32px)}
.track b{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.axis>span:last-child,.duration{text-align:right}
.duration{font-weight:550}
.scale,.plot{position:relative;height:100%}
.scale span{transform:translate(-50%,-50%);position:absolute;top:50%}
.plot{background:linear-gradient(to right,var(--chart-grid) 1px,transparent 1px) 0 0/var(--step) 100%;border-right:1px solid var(--chart-grid);display:flex;align-items:center}
.plot:before{content:'';position:absolute;inset:50% 0 auto 0;border-top:1px dashed var(--chart-grid)}
.interval{height:12px;position:absolute;left:var(--start);right:calc(100% - var(--end));background:linear-gradient(90deg,#0d9488,#24b7a8);border-radius:4px}
.clock{position:absolute;left:calc(var(--end) + 10px);font-size:11.5px;white-space:nowrap;color:var(--rs-fg-3);background:var(--pp-card);padding-inline:3px}
.before{left:auto;right:calc(100% - var(--start) + 10px)}
.selected, .selected .clock { background: var(--tint); }
.selected b, .selected .duration { color: var(--pp-teal-text); }
.selected .interval { box-shadow: 0 0 0 2px var(--pp-card), 0 0 0 3px var(--pp-teal); }
@container admin-main (width < 1000px) {
  .axis, .track { grid-template-columns: 122px 1fr 90px; }
  .clock { font-size: 10.5px; }
}
</style>
