import { watch } from 'vue'
import type { EChartsType } from 'echarts/core'

export function resizeChart(chart: EChartsType | undefined, entry?: ResizeObserverEntry) {
  if (!chart) return
  if (entry) {
    const width = Math.round(entry.contentRect.width)
    const height = Math.round(entry.contentRect.height)
    if (width < 1 || height < 1 || (width === chart.getWidth() && height === chart.getHeight())) return
    chart.resize({ width, height, animation: { duration: 0 } })
    return
  }
  chart.resize()
}

export function useReportChartResize(elements: () => (HTMLElement | null | undefined)[], charts: () => (EChartsType | null)[]) {
  let observer: ResizeObserver | undefined
  const observed = new Set<HTMLElement>()

  function resizeCharts(entries?: ResizeObserverEntry[]) {
    if (!observer) return
    for (const chart of charts()) {
      if (!chart) continue
      const entry = entries?.find(item => item.target === chart.getDom())
      if (!entries || entry) resizeChart(chart, entry)
    }
  }

  function syncObserved() {
    if (!observer) return
    const next = new Set(elements().filter((el): el is HTMLElement => Boolean(el)))
    for (const el of observed) {
      if (!next.has(el)) {
        observer.unobserve(el)
        observed.delete(el)
      }
    }
    for (const el of next) {
      if (!observed.has(el)) {
        observer.observe(el)
        observed.add(el)
      }
    }
  }

  watch(elements, syncObserved, { flush: 'post' })

  function startResizeListening() {
    if (!observer) observer = new ResizeObserver(resizeCharts)
    syncObserved()
  }

  function stopResizeListening() {
    observer?.disconnect()
    observer = undefined
    observed.clear()
  }

  return { startResizeListening, stopResizeListening }
}
