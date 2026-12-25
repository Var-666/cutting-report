<script setup lang="ts">
import type { EChartsOption } from 'echarts'
import type { EChartsType } from 'echarts/core'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useElementVisibility, useResizeObserver } from '@vueuse/core'
import { init, use } from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent, DataZoomComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import { resizeChart } from '@/composables/useReportChartResize'
import { chartTooltip } from '@/utils/reportChartTheme'
import { useReportChartTheme } from '@/composables/useReportChartTheme'

const props = defineProps<{ option: EChartsOption; label: string }>()
use([BarChart, LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, DataZoomComponent, SVGRenderer])
const element = ref<HTMLElement | null>(null)
const { isVisible: visible, stop } = useElementVisibility(element, {
  controls: true, rootMargin: '160px', initialValue: !('IntersectionObserver' in window),
})
let chart: EChartsType | undefined
const { darkMode, vars } = useReportChartTheme(() => { dispose(); draw() })
function dispose() { chart?.dispose(); chart = undefined }
function draw() {
  if (!visible.value || !element.value) return
  if (!chart) stop()
  chart ||= init(element.value, darkMode.value ? 'dark' : undefined, { renderer: 'svg' })
  const palette = vars.value
  chart.setOption({
    ...props.option,
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { color: palette.textColor2, fontFamily: palette.fontFamily },
    tooltip: { ...chartTooltip(palette), ...props.option.tooltip },
  }, { replaceMerge: ['series', 'xAxis', 'yAxis', 'dataZoom'] })
}
watch([visible, () => props.option], draw, { flush: 'post' })
onMounted(() => {
  useResizeObserver(element.value, ([entry] = []) => resizeChart(chart, entry))
  draw()
})
onBeforeUnmount(dispose)
</script>

<template><div ref="element" class="report-chart" role="img" :aria-label="label"></div></template>
<style scoped>.report-chart{width:100%;height:100%;min-height:var(--chart-height);min-width:0}</style>
