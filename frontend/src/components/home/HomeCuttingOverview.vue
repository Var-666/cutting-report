<script setup lang="ts">
import { computed } from 'vue'
import type { EChartsOption } from 'echarts'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import ReportChart from '@/components/reports/ReportChart.vue'
import { useChartPalette } from '@/theme/reportVariables'
import { useThemeStore } from '@/store/modules/theme'
import type { OverviewRow } from '@/composables/useProductionOverview'
import { comparisonChange } from '@/utils/comparisonMetrics'
import { overviewDay } from '@/api/productionOverview'
import { reportToday } from '@/api/reportDates'

const props = defineProps<{ rows: OverviewRow[] }>()

const theme = useThemeStore()
const vars = useChartPalette()
const darkMode = computed(() => theme.darkMode)

const loaded = computed(() => props.rows.flatMap(row => {
  const data = row.data
  if (!data || data.preparing) return []
  return [{
    row, data,
    tasks: data.metrics[0]?.value ?? null,
    length: data.metrics[1]?.value ?? null,
    hours: data.metrics[2]?.value ?? null,
  }]
}))

const loading = computed(() => props.rows.length > 0 && !loaded.value.length
  && props.rows.some(row => row.loading || row.preparing || row.data?.preparing))

const anyDemo = computed(() => loaded.value.some(item => item.data.demo))
const missingLines = computed(() => props.rows.filter(row => row.error && (!row.data || row.data.preparing)))
const incompleteLength = computed(() => loaded.value.some(item => item.length === null || item.data.missingCutLengthCount))
const outdated = computed(() => loaded.value.some(({ row, data }) =>
  row.error || data.stale || data.refreshFailed))
const updating = computed(() => props.rows.some(row => row.loading || row.preparing || row.data?.refreshing || row.data?.preparing))
const coverage = computed(() => {
  const notes = []
  if (missingLines.value.length) notes.push(`未计入 ${missingLines.value.length} 条失败产线`)
  if (outdated.value) notes.push('含未更新数据')
  else if (updating.value) notes.push('数据更新中')
  if (incompleteLength.value) notes.push('切割长度有缺测')
  if (loaded.value.some(item => item.hours === null)) notes.push('工时有缺测')
  return notes.join(' · ')
})

function sumMetric(key: 'tasks' | 'length' | 'hours') {
  if (!loaded.value.length) return null
  const rows = loaded.value.filter(item => key === 'tasks' || item.tasks !== 0)
  if (!rows.length) return 0
  const values = rows.map(item => item[key]).filter(value => value !== null)
  return values.length ? values.reduce((sum, value) => sum + value, 0) : null
}

const totalLength = computed(() => sumMetric('length'))
const totalTasks = computed(() => sumMetric('tasks'))
const totalHours = computed(() => sumMetric('hours'))

const yoyDelta = computed(() => {
  if (totalLength.value === null || loaded.value.length !== props.rows.length ||
      incompleteLength.value || outdated.value || updating.value) return null
  const days = new Set(loaded.value.map(item => overviewDay(item.data)))
  if (days.size !== 1 || days.has(null)) return null
  let previous = 0
  for (const { data } of loaded.value) {
    if (data.yearAgoValue == null || data.yearAgoValue < 0) return null
    previous += data.yearAgoValue
  }
  if (previous === 0) return null
  const delta = totalLength.value - previous
  // Decimal metre totals can differ by a floating-point rounding error across lines.
  const same = Math.abs(delta) <= Number.EPSILON * previous * loaded.value.length
  return comparisonChange(same ? 0 : delta / previous * 100)
})

const segments = computed(() => {
  const sum = totalLength.value ?? 0
  const tones = ['var(--home-cut-2)', 'var(--home-cut)', 'var(--home-cut-3)']
  return loaded.value.filter(item => item.length !== null).map((item, index) => ({
    id: item.row.line.id,
    name: item.row.line.name,
    share: sum > 0 ? ((item.length ?? 0) / sum) * 100 : 0,
    color: tones[index % tones.length],
  }))
})

const dailySeries = computed(() => {
  const totals = new Map<string, number>()
  const counts = new Map<string, number>()
  for (const item of loaded.value) {
    for (const point of item.data.dailyTrend ?? []) {
      if (point.value === null) continue
      totals.set(point.date, (totals.get(point.date) ?? 0) + point.value)
      counts.set(point.date, (counts.get(point.date) ?? 0) + 1)
    }
  }
  return [...totals.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, value]) => ({ date, value: Number(value.toFixed(1)), count: counts.get(date) ?? 0 }))
})

const today = computed(() => reportToday())
const chartOption = computed<EChartsOption>(() => {
  const cut = darkMode.value ? '#2dd4bf' : '#14b8a6'
  const lineDates = dailySeries.value.map(point => point.date.slice(5))
  const values = dailySeries.value.map(point => point.value)
  const lastDate = dailySeries.value.at(-1)?.date
  const splitColor = darkMode.value ? 'rgba(255,255,255,0.07)' : 'rgba(0,0,0,0.06)'
  return {
    grid: { left: 40, right: 24, top: 12, bottom: 22 },
    tooltip: {
      trigger: 'axis',
      renderMode: 'richText',
      axisPointer: { type: 'line', lineStyle: { color: vars.value.borderColor, type: 'dashed' } },
      formatter: params => {
        const list = Array.isArray(params) ? params : [params]
        const dataIndex = list[0]?.dataIndex
        const item = typeof dataIndex === 'number' ? dailySeries.value[dataIndex] : undefined
        if (!item) return ''
        const suffix = item.date === today.value ? '（今日未完）' : ''
        return `${item.date.slice(5)}${suffix}\n${item.value.toLocaleString('zh-CN', { maximumFractionDigits: 1 })} 米`
      },
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: lineDates,
      axisLine: { lineStyle: { color: splitColor } },
      axisTick: { show: false },
      axisLabel: {
        color: vars.value.textColor3,
        fontSize: 11,
        formatter: (value: string) => value === today.value.slice(5) ? `${value} 今日` : value,
      },
    },
    yAxis: {
      type: 'value',
      splitNumber: 2,
      axisLabel: {
        color: vars.value.textColor3,
        fontSize: 11,
        formatter: (val: number) => val >= 1000 ? `${Number((val / 1000).toFixed(1))}k` : String(val),
      },
      splitLine: { lineStyle: { color: splitColor, type: 'dashed' } },
    },
    series: [{
      type: 'line',
      smooth: 0.25,
      symbol: 'circle',
      symbolSize: (_, params) => (dailySeries.value[params.dataIndex]?.date === lastDate ? 7 : 0),
      showSymbol: true,
      data: values,
      lineStyle: { color: cut, width: 2 },
      itemStyle: { color: cut, borderColor: darkMode.value ? '#1c1c1f' : '#ffffff', borderWidth: 2 },
      areaStyle: {
        color: {
          type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: darkMode.value ? 'rgba(45,212,191,0.20)' : 'rgba(20,184,166,0.18)' },
            { offset: 1, color: darkMode.value ? 'rgba(45,212,191,0)' : 'rgba(20,184,166,0)' },
          ],
        },
      },
    }],
  }
})

function formatNumber(value: number | null, precision = 2) {
  return value === null ? '—' : value.toLocaleString('zh-CN', { minimumFractionDigits: precision, maximumFractionDigits: precision })
}
</script>

<template>
  <Card class="home-cutting-overview min-w-0 justify-between gap-4 p-5 sm:p-6">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2 text-xs">
          <span class="text-muted-foreground">激光切割本月累计</span>
          <span v-if="anyDemo" class="rounded px-1.5 py-0.5 font-medium" style="background:var(--home-weld-soft);color:var(--home-weld-text)">演示数据</span>
        </div>
        <Skeleton v-if="loading" class="mt-2 h-10 w-52" />
        <div v-else class="mt-1 flex flex-wrap items-baseline gap-2.5 tabular-nums">
          <span class="home-cutting-hero font-semibold tracking-tight leading-tight">
            {{ formatNumber(totalLength, 2) }}
          </span>
          <span v-if="totalLength !== null" class="text-sm text-muted-foreground">米</span>
          <span v-if="yoyDelta !== null" class="rounded-full px-2 py-0.5 text-xs font-medium"
            :style="yoyDelta.direction !== 'down' ? { background: 'var(--home-cut-soft)', color: 'var(--home-cut-text)' } : { background: 'var(--home-err-soft)', color: 'var(--home-err-text)' }">
            <template v-if="yoyDelta.direction === 'flat'">与去年同期持平</template>
            <template v-else>{{ yoyDelta.direction === 'up' ? '↑' : '↓' }} {{ typeof yoyDelta.value === 'number' ? yoyDelta.value.toFixed(1) : yoyDelta.value }}% 较去年同期</template>
          </span>
          <span v-if="coverage" class="text-xs font-medium" style="color:var(--home-err-text)">
            {{ coverage }}
          </span>
        </div>
      </div>

      <div class="home-cutting-meta flex shrink-0 items-center gap-6 text-xs tabular-nums">
        <div>
          <div class="text-muted-foreground">任务</div>
          <div class="home-cutting-sub mt-0.5 font-semibold">{{ loading ? '—' : totalTasks === null ? '—' : `${totalTasks.toLocaleString('zh-CN')} 项` }}</div>
        </div>
        <div>
          <div class="text-muted-foreground">工时</div>
          <div class="home-cutting-sub mt-0.5 font-semibold">{{ loading ? '—' : totalHours === null ? '—' : `${totalHours.toFixed(1)} h` }}</div>
        </div>
      </div>
    </div>

    <!-- Composition bridge bar (One Fact, One Place: shares live here, not repeated on cards) -->
    <div v-if="segments.length || missingLines.length" class="space-y-1.5">
      <div class="home-cutting-bridge flex w-full gap-0.5 overflow-hidden rounded-full bg-muted">
        <span v-for="seg in segments" :key="seg.id" :style="{ width: `${seg.share}%`, background: seg.color }" />
      </div>
      <div class="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground tabular-nums">
        <span v-for="seg in segments" :key="seg.id" class="inline-flex items-center gap-1.5">
          <i class="size-2 rounded-full" :style="{ background: seg.color }" aria-hidden="true" />
          {{ seg.name }} · {{ Math.round(seg.share) }}%
        </span>
        <span v-for="line in missingLines" :key="line.line.id" class="inline-flex items-center gap-1.5" style="color:var(--home-err-text)">
          <i class="size-2 rounded-full" style="background:var(--home-err)" aria-hidden="true" />
          {{ line.line.name }} · 未计入
        </span>
      </div>
    </div>

    <!-- Unified teal area wave using real daily_records from leadership snapshots -->
    <div class="home-cutting-chart">
      <Skeleton v-if="loading" class="home-cutting-chart-box w-full rounded-lg" />
      <ReportChart v-else-if="dailySeries.length > 1" :option="chartOption" label="激光切割本月每日长度趋势" />
      <div v-else class="home-cutting-chart-box flex items-center justify-center rounded-xl bg-muted/60 text-xs text-muted-foreground">
        {{ loaded.length ? '本月暂无多日切割趋势数据' : '暂无可用切割快照' }}
      </div>
    </div>
  </Card>
</template>

<style scoped>
.home-cutting-overview {
  box-shadow: var(--surface-shadow);
  padding: clamp(20px, 1.5cqi, 28px);
  gap: clamp(16px, 1.3cqi, 24px);
}
.home-cutting-hero {
  font-size: clamp(30px, 2.35cqi, 42px);
}
.home-cutting-sub {
  font-size: clamp(14px, 1.05cqi, 18px);
}
.home-cutting-bridge {
  height: clamp(6px, 0.5cqi, 9px);
}
.home-cutting-chart-box,
.home-cutting-chart :deep(.report-chart) {
  height: clamp(128px, 11.5cqi, 210px);
  min-height: clamp(128px, 11.5cqi, 210px);
}
</style>
