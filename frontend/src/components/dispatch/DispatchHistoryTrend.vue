<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import { Button } from '@/components/ui/button'
import type { DispatchTrend } from '../../api/generated/types.gen'
import type { DispatchTrendFilters } from '../../api/dispatch'
import type { EChartsType } from 'echarts/core'
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { graphic, init, use } from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import AppSelect from '@/components/common/AppSelect.vue'
import ReportPeriodPicker from '@/components/reports/ReportPeriodPicker.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import { useThemeStore } from '@/store/modules/theme'

const props = defineProps<{
  trend: DispatchTrend | null
  filters: DispatchTrendFilters
  loading: boolean
  error: string
  selectedDateType?: 'sent' | 'completed'
  selectedDay: string
  selectionLabel?: string
  machineIps: string[]
  machineName: (ip: string) => string
  disabled: boolean
}>()
const emit = defineEmits<{
  apply: [filters: DispatchTrendFilters]
  'select-day': [day: string, dateType: 'sent' | 'completed']
  clear: []
  retry: []
}>()
use([BarChart, GridComponent, TooltipComponent, SVGRenderer])
const theme = useChartPalette()
const themeStore = useThemeStore()
const element = ref<HTMLElement | null>(null)
const validationError = ref('')
const isEmpty = computed(() => props.trend?.items.every(item => item.sent_count === 0 && item.completed_count === 0))
let chart: EChartsType | undefined
let observer: ResizeObserver | undefined
let active = false

const chipText = computed(() => {
  if (props.selectedDay) {
    return `${props.selectedDay}${props.selectedDateType === 'completed' ? ' · 完成' : ''}`
  }
  return '全部记录'
})

function makeGradient(topColor: string, bottomColor: string) {
  return new graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: topColor },
    { offset: 1, color: bottomColor },
  ])
}

function applyPeriod(period: { startDate: string; endDate: string }) {
  validationError.value = ''
  emit('apply', { ...props.filters, start_date: period.startDate, end_date: period.endDate })
}
function selectMachine(value: string) {
  emit('apply', { ...props.filters, machine_ip: value || undefined })
}
function selectChartDay(day: string, dateType?: 'sent' | 'completed') {
  if (props.disabled || props.loading) return
  const item = props.trend?.items.find(row => row.date === day)
  if (!item) return
  emit('select-day', day, dateType || (item.sent_count === 0 && item.completed_count > 0 ? 'completed' : 'sent'))
}
function draw() {
  if (!active || !element.value || !props.trend) return
  if (!chart) {
    chart = init(element.value, undefined, { renderer: 'svg' })
    chart.on('click', params => {
      if (params.componentType === 'xAxis') selectChartDay(String(params.value))
      else if (params.componentType === 'series') selectChartDay(params.name, params.seriesName === '加工完成' ? 'completed' : 'sent')
    })
    chart.getZr().on('click', (event: { target?: unknown; offsetX: number; offsetY: number }) => {
      if (event.target || !chart?.containPixel({ gridIndex: 0 }, [event.offsetX, event.offsetY])) return
      const index = Number(chart.convertFromPixel({ xAxisIndex: 0 }, event.offsetX))
      const item = props.trend?.items[index]
      if (item) selectChartDay(item.date)
    })
  }
  const dark = themeStore.darkMode
  const axisColor = dark ? '#9ca3af' : '#525866'
  const gridColor = dark ? 'rgba(255, 255, 255, 0.07)' : 'rgba(15, 23, 42, 0.065)'
  const teal = dark ? '#2dd4bf' : '#0d9488'
  const sky = dark ? '#38bdf8' : '#0284c7'
  const sentGrad = makeGradient(
    dark ? 'rgba(94, 234, 212, 0.56)' : 'rgba(20, 184, 166, 0.54)',
    dark ? 'rgba(45, 212, 191, 0.16)' : 'rgba(13, 148, 136, 0.18)',
  )
  const doneGrad = makeGradient(
    dark ? 'rgba(125, 211, 252, 0.56)' : 'rgba(14, 165, 233, 0.52)',
    dark ? 'rgba(56, 189, 248, 0.16)' : 'rgba(2, 132, 199, 0.16)',
  )
  const items = props.trend.items
  chart.setOption({
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { color: axisColor, fontFamily: theme.value.fontFamily },
    grid: { left: 40, right: 18, top: 18, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: dark ? 'rgba(24, 24, 27, 0.96)' : 'rgba(17, 24, 39, 0.94)',
      borderColor: dark ? 'rgba(255, 255, 255, 0.10)' : 'transparent',
      borderWidth: dark ? 1 : 0,
      padding: [8, 12],
      extraCssText: 'border-radius:8px;box-shadow:0 8px 24px rgba(0,0,0,0.18);',
      textStyle: { color: '#f9fafb', fontSize: 12 },
      axisPointer: {
        type: 'shadow',
        shadowStyle: { color: dark ? 'rgba(255,255,255,0.06)' : 'rgba(15,23,42,0.045)' },
      },
      formatter(params: unknown) {
        const list = Array.isArray(params) ? params as Array<{ axisValue?: string; seriesName?: string; value?: number }> : []
        const date = list[0]?.axisValue ?? ''
        const rows = list.map(entry => {
          const color = entry.seriesName === '加工完成' ? sky : teal
          return `<div style="display:flex;align-items:center;justify-content:space-between;gap:16px;line-height:1.65;">
            <span style="display:inline-flex;align-items:center;gap:6px;color:#d4d4d8;"><i style="width:7px;height:7px;border-radius:99px;background:${color};display:inline-block;"></i>${entry.seriesName ?? ''}</span>
            <strong style="font-variant-numeric:tabular-nums;color:#f9fafb;">${entry.value ?? 0} 条</strong>
          </div>`
        }).join('')
        return `<div style="font-weight:600;margin-bottom:4px;font-variant-numeric:tabular-nums;color:#ffffff;">${date}（点击筛选）</div>${rows}`
      },
    },
    xAxis: {
      type: 'category',
      data: items.map(item => item.date),
      triggerEvent: true,
      axisTick: { show: false },
      axisLabel: { hideOverlap: true, color: axisColor, fontSize: 12, margin: 10, formatter: (value: string) => value.slice(5) },
      axisLine: { lineStyle: { color: dark ? 'rgba(255,255,255,0.10)' : 'rgba(15,23,42,0.10)' } },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      splitNumber: 3,
      axisLabel: { color: axisColor, fontSize: 12 },
      splitLine: { lineStyle: { color: gridColor } },
    },
    series: [
      {
        type: 'bar',
        name: '成功派发',
        barMaxWidth: 22,
        barGap: '14%',
        itemStyle: { color: sentGrad, borderRadius: [4, 4, 0, 0] },
        data: items.map(item => ({
          value: item.sent_count,
          itemStyle: { opacity: props.selectedDay && props.selectedDay !== item.date ? 0.3 : 1 },
        })),
      },
      {
        type: 'bar',
        name: '加工完成',
        barMaxWidth: 22,
        itemStyle: { color: doneGrad, borderRadius: [4, 4, 0, 0] },
        data: items.map(item => ({
          value: item.completed_count,
          itemStyle: { opacity: props.selectedDay && props.selectedDay !== item.date ? 0.3 : 1 },
        })),
      },
    ],
  }, true)
}
function activate() {
  active = true
  if (element.value && !observer) {
    observer = new ResizeObserver(() => chart?.resize())
    observer.observe(element.value)
  }
  draw()
}
function dispose() {
  active = false
  observer?.disconnect()
  observer = undefined
  chart?.dispose()
  chart = undefined
}
watch(() => [props.trend, props.selectedDay, theme.value, themeStore.darkMode], draw, { flush: 'post' })
onMounted(activate)
onActivated(activate)
onDeactivated(dispose)
onBeforeUnmount(dispose)
</script>

<template>
  <div class="dh-trend" :aria-busy="loading">
    <!-- 单行统一顶栏：标题 + 当前筛选胶囊 + 图例 | 日期 + 机床 + 清除筛选 -->
    <header class="dh-head">
      <div class="dh-head-left">
        <h2>派发记录</h2>
        <span class="dh-chip" :class="{ active: Boolean(selectedDay) }" :title="selectionLabel">
          {{ chipText }}
        </span>
        <span class="dh-legend" aria-hidden="true">
          <span><i class="lg-teal" />成功派发</span>
          <span><i class="lg-sky" />加工完成</span>
        </span>
        <span v-if="loading && trend" class="dh-updating" role="status">正在更新…</span>
      </div>

      <div class="dh-filters" aria-label="派发统计筛选">
        <div class="dh-period">
          <ReportPeriodPicker
            :start-date="filters.start_date"
            :end-date="filters.end_date"
            :disabled="disabled"
            @apply="applyPeriod"
            @validation-error="validationError = $event"
          />
        </div>
        <div class="dh-machine">
          <AppSelect
            aria-label="派发记录机床"
            :model-value="filters.machine_ip || ''"
            :disabled="disabled"
            @update:model-value="selectMachine"
          >
            <option value="">全部机床</option>
            <option v-for="ip in machineIps" :key="ip" :value="ip">{{ machineName(ip) }} · {{ ip }}</option>
          </AppSelect>
        </div>
        <Button variant="outline" size="sm" class="dh-clear" :disabled="disabled" @click="emit('clear')">清除筛选</Button>
      </div>
    </header>

    <p v-if="validationError" class="dh-error" role="alert">{{ validationError }}</p>
    <div v-if="error && trend" class="dh-error" role="alert">趋势更新失败：{{ error }}<Button variant="link" :disabled="loading" @click="emit('retry')">重试</Button></div>
    <ReportPanelState v-if="!trend" :type="error ? 'error' : 'loading'" :title="error ? '趋势读取失败' : '正在读取派发趋势'" :message="error" :action-label="error ? '重试' : ''" @action="emit('retry')" />
    <div v-show="trend" class="dh-chart-wrap">
      <div ref="element" class="dh-chart" role="img" aria-label="每日派发和加工完成任务数柱状图，点击柱子筛选对应日期明细" />
      <p v-if="trend && isEmpty" class="dh-empty-note" role="status">所选区间暂无派发或完成记录。</p>
    </div>
  </div>
</template>

<style scoped>
.dh-trend {
  --dh-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --dh-teal: light-dark(#0d9488, #2dd4bf);
  --dh-teal-text: light-dark(#0f766e, #5eead4);
  --dh-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --dh-sky: light-dark(#0284c7, #38bdf8);
  font-variant-numeric: tabular-nums lining-nums;
}

.dh-head {
  padding: 12px 18px;
  border-bottom: 1px solid var(--dh-border);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
}
.dh-head-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.dh-head-left h2 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 650;
  letter-spacing: -0.01em;
  color: var(--foreground);
}
.dh-chip {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 9px;
  border-radius: 99px;
  font-size: 12px;
  font-weight: 550;
  background: var(--dh-teal-soft);
  color: var(--dh-teal-text);
  white-space: nowrap;
}
.dh-legend {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  margin-left: 4px;
  font-size: 12px;
  color: var(--muted-foreground);
}
.dh-legend span { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
.dh-legend i { width: 9px; height: 9px; border-radius: 2px; display: inline-block; }
.lg-teal { background: var(--dh-teal); }
.lg-sky { background: var(--dh-sky); }
.dh-updating { font-size: 12px; color: var(--muted-foreground); }

.dh-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.dh-period :deep(.report-period-picker) {
  display: inline-flex;
  align-items: center;
  width: auto;
}
.dh-period :deep(.report-period-picker__label) {
  display: none;
}
.dh-period :deep(.report-period-picker__trigger) {
  width: auto;
  max-width: 360px;
  height: 30px;
  min-height: 30px;
  padding-inline: 10px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.dh-machine :deep(.app-select) { width: 168px; }
.dh-machine :deep([data-slot="select-trigger"]) { height: 30px; min-height: 30px; font-size: 12px; }
.dh-clear { height: 30px; min-height: 30px; font-size: 12px; padding-inline: 11px; }

.dh-chart-wrap {
  padding: 12px 18px 8px;
  border-bottom: 1px solid var(--dh-border);
}
.dh-chart { width: 100%; height: 212px; cursor: pointer; }
.dh-empty-note { margin: 4px 0 6px; font-size: 12px; color: var(--muted-foreground); text-align: center; }
.dh-error { margin: 8px 18px 0; color: rgb(var(--error-color)); font-size: 12px; }

@media (max-width: 720px) {
  .dh-head { padding: 12px; }
  .dh-filters { width: 100%; }
  .dh-machine :deep(.app-select) { width: 100%; }
}
</style>
