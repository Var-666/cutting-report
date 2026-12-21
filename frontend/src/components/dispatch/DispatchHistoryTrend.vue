<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { useChartPalette } from '@/theme/reportVariables'
import { Button } from '@/components/ui/button'
import type { DispatchTrend } from '../../api/generated/types.gen'
import type { DispatchTrendFilters } from '../../api/dispatch'
import type { EChartsType } from 'echarts/core'
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { init, use } from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import AppSelect from '@/components/common/AppSelect.vue'
import ReportPeriodPicker from '@/components/reports/ReportPeriodPicker.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'

const props = defineProps<{
  trend: DispatchTrend | null
  filters: DispatchTrendFilters
  loading: boolean
  error: string
  selectedDateType?: 'sent' | 'completed'
  selectedDay: string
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
use([BarChart, GridComponent, TooltipComponent, LegendComponent, SVGRenderer])
const theme = useChartPalette()
const element = ref<HTMLElement | null>(null)
const validationError = ref('')
const isEmpty = computed(() => props.trend?.items.every(item => item.sent_count === 0 && item.completed_count === 0))
let chart: EChartsType | undefined
let observer: ResizeObserver | undefined
let active = false

function applyPeriod(period: { startDate: string; endDate: string }) {
  validationError.value = ''
  emit('apply', { ...props.filters, start_date: period.startDate, end_date: period.endDate })
}
function selectMachine(value: string) {
  emit('apply', { ...props.filters, machine_ip: value || undefined })
}
function selectDayOption(value: string) {
  const [day, dateType] = value.split('|')
  if (day && (dateType === 'sent' || dateType === 'completed')) emit('select-day', day, dateType)
}
function selectChartDay(day: string, dateType?: 'sent' | 'completed') {
  if (props.disabled || props.loading) return
  const item = props.trend?.items.find(item => item.date === day)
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
  const items = props.trend.items
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    textStyle: { color: theme.value.textColor2, fontFamily: theme.value.fontFamily },
    grid: { left: 48, right: 20, top: 48, bottom: 36 },
    legend: { top: 0, data: ['成功派发', '加工完成'], textStyle: { color: theme.value.textColor2 } },
    tooltip: { trigger: 'axis', backgroundColor: theme.value.popoverColor, borderColor: theme.value.borderColor,
      textStyle: { color: theme.value.textColor1 }, axisPointer: { type: 'shadow' } },
    xAxis: { type: 'category', data: items.map(item => item.date), triggerEvent: true,
      axisLabel: { hideOverlap: true, color: theme.value.textColor2, formatter: (value: string) => value.slice(5) },
      axisLine: { lineStyle: { color: theme.value.borderColor } } },
    yAxis: { type: 'value', name: '任务数（条）', minInterval: 1,
      nameTextStyle: { color: theme.value.textColor2 }, axisLabel: { color: theme.value.textColor2 },
      splitLine: { lineStyle: { color: theme.value.dividerColor } } },
    series: [{ type: 'bar', name: '成功派发', barMaxWidth: 32, itemStyle: { color: theme.value.infoColor },
      data: items.map(item => ({ value: item.sent_count, itemStyle: { opacity: props.selectedDay && props.selectedDay !== item.date ? 0.35 : 1 } })) },
      { type: 'bar', name: '加工完成', barMaxWidth: 32, itemStyle: { color: theme.value.successColor },
        data: items.map(item => ({ value: item.completed_count, itemStyle: { opacity: props.selectedDay && props.selectedDay !== item.date ? 0.35 : 1 } })) }],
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
watch(() => [props.trend, props.selectedDay, theme.value], draw, { flush: 'post' })
onMounted(activate)
onActivated(activate)
onDeactivated(dispose)
onBeforeUnmount(dispose)
</script>

<template>
  <div class="dispatch-trend" :aria-busy="loading">
    <div class="dispatch-trend__heading"><h3>每日派发与完成趋势</h3><span v-if="loading && trend" role="status">正在更新…</span></div>
    <div class="dispatch-trend__filters" aria-label="派发统计筛选">
      <ReportPeriodPicker :start-date="filters.start_date" :end-date="filters.end_date" :disabled="disabled" @apply="applyPeriod" @validation-error="validationError = $event" />
      <Field orientation="horizontal" v-slot="{ controlId }">
        <FieldLabel :for="controlId">机床</FieldLabel>
        <AppSelect :id="controlId" aria-label="派发记录机床" :model-value="filters.machine_ip || ''" :disabled="disabled" @update:model-value="selectMachine"><option value="">全部机床</option><option v-for="ip in machineIps" :key="ip" :value="ip">{{ machineName(ip) }} · {{ ip }}</option></AppSelect>
      </Field>
      <Button variant="outline" :disabled="disabled" @click="emit('clear')">清除筛选 / 全部记录</Button>
    </div>
    <details class="dispatch-trend__note"><summary>统计口径</summary><p>派发按首次成功时间、完成按魔盒完成时间统计。同一任务的重试和重复回调只计一次，撤销保留原成功次数。{{ trend?.timezone ? `时区 ${trend.timezone}。` : '' }}</p></details>
    <p v-if="validationError" class="dispatch-trend__error" role="alert">{{ validationError }}</p>
    <div v-if="error && trend" class="dispatch-trend__error" role="alert">趋势更新失败：{{ error }}<Button variant="link" :disabled="loading" @click="emit('retry')">重试</Button></div>
    <ReportPanelState v-if="!trend" :type="error ? 'error' : 'loading'" :title="error ? '趋势读取失败' : '正在读取派发趋势'" :message="error" :action-label="error ? '重试' : ''" @action="emit('retry')" />
    <div v-show="trend" ref="element" class="dispatch-trend__chart" role="img" aria-label="每日派发和加工完成任务数柱状图，可通过下方日期选择查看对应明细"></div>
    <p v-if="trend && isEmpty" class="dispatch-trend__note" role="status">所选区间暂无派发或完成记录。</p>
    <Field v-if="trend" class="dispatch-trend__day" orientation="horizontal" v-slot="{ controlId }">
      <FieldLabel :for="controlId">查看某日明细</FieldLabel>
      <AppSelect :id="controlId" aria-label="查看某日派发或完成明细" :model-value="selectedDay ? `${selectedDay}|${selectedDateType || 'sent'}` : ''" :disabled="disabled || loading" @update:model-value="selectDayOption"><option value="" disabled>点击图表或选择日期</option><template v-for="item in trend.items" :key="item.date"><option :value="`${item.date}|sent`">{{ item.date }} · 派发 {{ item.sent_count }} 条</option><option :value="`${item.date}|completed`">{{ item.date }} · 完成 {{ item.completed_count }} 条</option></template></AppSelect>
    </Field>
  </div>
</template>

<style scoped>
.dispatch-trend { padding:var(--space-4); border-bottom:var(--border-width) solid var(--theme-border-color); }
.dispatch-trend__heading,.dispatch-trend__filters { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-3); }
.dispatch-trend__heading { justify-content:space-between; margin-bottom:var(--space-3); }
.dispatch-trend__heading h3 { margin:0; color:var(--text-color-1); font-size:var(--font-section-title); }
.dispatch-trend__heading > span,.dispatch-trend__note { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.dispatch-trend__filters [data-slot="field"],.dispatch-trend__day { display:flex; align-items:center; gap:var(--space-2); min-width:0; color:var(--text-color-2); font-size:var(--font-auxiliary); }
.dispatch-trend__filters .app-select { width:240px; }
.dispatch-trend__filters :deep([data-slot="button"]),.dispatch-trend__filters :deep([data-slot="select-trigger"]) { min-height:var(--control-height); }
.dispatch-trend__day { margin-top:var(--space-3); }
.dispatch-trend__day .app-select { width:260px; }
.dispatch-trend__note { margin:var(--space-3) 0 0; line-height:1.6; }
.dispatch-trend__chart { width:100%; height:var(--trend-chart-height); }
.dispatch-trend__error { color:rgb(var(--error-color)); font-size:var(--font-auxiliary); }
@media(max-width:560px) {
  .dispatch-trend { padding:var(--space-3); }
  .dispatch-trend__filters { align-items:stretch; flex-direction:column; }
  .dispatch-trend__filters [data-slot="field"] { flex-direction:column; align-items:stretch; }
  .dispatch-trend__filters .app-select { width:100%; }
  .dispatch-trend__day { align-items:stretch; flex-direction:column; }
  .dispatch-trend__day .app-select { width:100%; }
}
</style>
