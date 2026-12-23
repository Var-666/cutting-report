<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import { computed } from 'vue'
import type { ProfileCuttingBucket } from '@/api/generated/types.gen'
import { profileProductionOption, profileRunOption } from '@/utils/profileCuttingChart.ts'
import ReportChart from '@/components/reports/AsyncReportChart'

const props = defineProps<{ kind: 'production' | 'processing'; rows: ProfileCuttingBucket[]; hourly: boolean; busy: boolean }>()
const theme = useChartPalette()

const title = computed(() => props.kind === 'production' ? '生产趋势' : '设备运行趋势')
const subtitle = computed(() => props.hourly ? '按小时' : '按天')
const chartLabel = computed(() => props.kind === 'production' ? '零件与整料切割长度趋势' : '运行待机时长与稼动率趋势')

const hasChartData = computed(() => props.rows.some(row => props.kind === 'production'
  ? (row.activity.part_length_m !== null || row.cut_length_m !== null)
  : row.activity.utilization !== null))

const option = computed(() => props.kind === 'production'
  ? profileProductionOption(props.rows, props.hourly ? 'hour' : 'day', theme.value)
  : profileRunOption(props.rows, props.hourly ? 'hour' : 'day', theme.value))
</script>

<template>
  <article class="pc-chart-card" :aria-busy="busy">
    <header class="pc-chart-hd">
      <div class="pc-chart-title">
        <h2>{{ title }}</h2>
        <span class="pc-chart-meta">{{ subtitle }}</span>
      </div>
      <div v-if="kind === 'production'" class="pc-chart-legend" aria-hidden="true">
        <span><i class="lg-box teal" />零件切割 (m)</span>
        <span><i class="lg-box sky" />整料切割 (m)</span>
      </div>
      <div v-else class="pc-chart-legend" aria-hidden="true">
        <span><i class="lg-box teal" />运行 (分)</span>
        <span><i class="lg-box sky" />待机 (分)</span>
        <span><i class="lg-line" />稼动率 (%)</span>
      </div>
    </header>

    <div class="pc-chart-body">
      <div v-if="busy && !hasChartData" class="pc-chart-state" role="status">正在读取趋势数据…</div>
      <div v-else-if="!hasChartData" class="pc-chart-state">暂无可绘制的数据</div>
      <ReportChart v-else :option="option" :label="chartLabel" aria-hidden="true" />
    </div>
  </article>
</template>

<style scoped>
.pc-chart-card {
  --pc-card: light-dark(#ffffff, #1c1c1f);
  --pc-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .08));
  --pc-fg: light-dark(#111827, #f3f3f5);
  --pc-fg-3: light-dark(#64748b, #9ca3af);
  --pc-teal: light-dark(#0d9488, #2dd4bf);
  --pc-sky: light-dark(#0284c7, #38bdf8);
  --pc-amber: light-dark(#d97706, #f59e0b);
  --pc-shadow: light-dark(0 1px 2px rgb(15 23 42 / .03), 0 1px 2px rgb(0 0 0 / .28));

  background: var(--pc-card);
  border: 1px solid var(--pc-border);
  border-radius: 14px;
  box-shadow: var(--pc-shadow);
  overflow: hidden;
  min-width: 0;
  display: flex;
  flex-direction: column;
  font-variant-numeric: tabular-nums lining-nums;
}
.pc-chart-hd {
  padding: 13px 18px;
  border-bottom: 1px solid var(--pc-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.pc-chart-title { display: flex; align-items: baseline; gap: 8px; }
.pc-chart-hd h2 { margin: 0; font-size: 15px; font-weight: 650; letter-spacing: -0.01em; color: var(--pc-fg); }
.pc-chart-meta { font-size: 12px; color: var(--pc-fg-3); }
.pc-chart-legend { display: inline-flex; align-items: center; gap: 13px; font-size: 12px; color: var(--pc-fg-3); }
.pc-chart-legend span { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.lg-box { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.lg-box.teal { background: var(--pc-teal); }
.lg-box.sky { background: var(--pc-sky); }
.lg-line { width: 14px; height: 2px; border-radius: 2px; background: var(--pc-amber); display: inline-block; position: relative; }
.lg-line::after {
  content: '';
  position: absolute;
  left: 50%;
  top: 50%;
  width: 5px;
  height: 5px;
  transform: translate(-50%, -50%);
  border-radius: 99px;
  background: var(--pc-card);
  border: 1.5px solid var(--pc-amber);
}
.pc-chart-body { padding: 10px 14px 8px; height: clamp(256px, 16.5cqi, 340px); min-width: 0; }
.pc-chart-body :deep(.report-chart) { height: 100%; min-height: 232px; }
.pc-chart-state { height: 100%; display: flex; align-items: center; justify-content: center; font-size: 13px; color: var(--pc-fg-3); }
</style>
