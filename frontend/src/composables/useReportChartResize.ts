import type { EChartsType } from 'echarts/core'

export function resizeChart(chart: EChartsType | undefined, entry?: ResizeObserverEntry) {
  if (!chart) return
  if (entry) {
    const { width, height } = entry.contentRect
    if (!width || !height || (Math.round(width) === chart.getWidth() && Math.round(height) === chart.getHeight())) return
  }
  chart.resize()
}

export function useReportChartResize(elements: () => (HTMLElement | null | undefined)[], charts: () => (EChartsType | null)[]) {
  let observer: ResizeObserver | undefined
  function resizeCharts(entries?: ResizeObserverEntry[]) {
    if (!observer) return
    for (const chart of charts()) {
      if (!chart) continue
      const entry = entries?.find(item => item.target === chart.getDom())
      if (!entries || entry) resizeChart(chart, entry)
    }
  }
  function startResizeListening() {
    if (observer) return
    observer = new ResizeObserver(resizeCharts)
    for (const element of elements()) if (element) observer.observe(element)
  }
  function stopResizeListening() {
    observer?.disconnect()
    observer = undefined
  }
  return { startResizeListening, stopResizeListening }
}
