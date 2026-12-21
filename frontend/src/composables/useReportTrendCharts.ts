import { ref, type Ref } from 'vue'
import type { EChartsOption } from 'echarts'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { init, use, type EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import type ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import { createReportChartGrid } from '../utils/reportChartTheme'
import { useReportChartResize } from './useReportChartResize'
import { useReportChartTheme } from './useReportChartTheme'

export function useReportTrendCharts(
  pageActive: Ref<boolean>, report: Ref<unknown>, monthlyReport: Ref<unknown>,
  option: (monthly: boolean, theme: ReturnType<typeof useReportChartTheme>) => EChartsOption,
) {
  use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
  const theme = useReportChartTheme(() => { disposeCharts(); renderCharts() })
  const primaryPanel = ref<InstanceType<typeof ReportTrendPanel> | null>(null)
  const monthlyPanel = ref<InstanceType<typeof ReportTrendPanel> | null>(null)
  let primaryChart: EChartsType | null = null
  let monthlyChart: EChartsType | null = null
  const resize = useReportChartResize(
    () => [primaryPanel.value?.getChartElement(), monthlyPanel.value?.getChartElement()],
    () => pageActive.value ? [primaryChart, monthlyChart] : [],
  )

  function draw(chart: EChartsType | null, element: HTMLElement, monthly: boolean) {
    const { fontFamily, popoverColor, borderColor, textColor1 } = theme.vars.value
    chart ||= init(element, theme.darkMode.value ? 'dark' : undefined)
    chart.setOption<EChartsOption>({
      animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      animationDuration: 300, animationDurationUpdate: 200,
      backgroundColor: 'transparent', textStyle: { fontFamily },
      tooltip: { trigger: 'axis', backgroundColor: popoverColor, borderColor, textStyle: { color: textColor1 } },
      grid: createReportChartGrid(),
      ...option(monthly, theme),
    }, true)
    return chart
  }

  function renderCharts({ primary = true, monthly = true } = {}) {
    if (!pageActive.value) return
    const main = primaryPanel.value?.getChartElement()
    const summary = monthlyPanel.value?.getChartElement()
    if (primary && main && report.value) primaryChart = draw(primaryChart, main, false)
    if (monthly && summary && monthlyReport.value) monthlyChart = draw(monthlyChart, summary, true)
  }

  function disposeCharts() {
    primaryChart?.dispose()
    monthlyChart?.dispose()
    primaryChart = monthlyChart = null
  }

  function chartsMissing() { return !primaryChart || Boolean(monthlyReport.value && !monthlyChart) }

  return { primaryPanel, monthlyPanel, renderCharts, disposeCharts, chartsMissing, ...resize }
}
