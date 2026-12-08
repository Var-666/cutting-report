import type { PdmStatisticsReport, PdmSummaryTable } from '../src/api/generated/types.gen'

export const totals = { total: 4, completed: 2, on_time: 1, total_rate: 50, on_time_rate: 25 }
export function table(grouped = false): PdmSummaryTable {
  return { key: grouped ? 'equipment:all:profession' : 'equipment:summary', kind: 'equipment', title: '设备资料计划完成汇总表', scope_label: grouped ? '所有项目－分专业' : '所有项目', group_label: grouped ? '专业' : null,
    rows: grouped ? [
      { category: '技术协议-按设备计', group_id: 'f1', group_name: '船体', subtotal: false, ...totals },
      { category: '技术协议-按设备计', group_id: '', group_name: '总计', subtotal: true, ...totals },
    ] : [{ category: '技术协议-按设备计', group_id: '', group_name: '', subtotal: false, ...totals }], totals }
}

export const period = { start_date: '2026-11-01', end_date: '2026-11-30' } satisfies Pick<PdmStatisticsReport, 'start_date' | 'end_date'>

export function checkElement(root: ParentNode, selector: string): Element {
  const element = root.querySelector(selector)
  if (!element) throw new Error(`Missing element ${selector}`)
  return element
}

export function renderedDocument(html: string): Document {
  return new DOMParser().parseFromString(html, 'text/html')
}
