import type { PdmCounts, PdmStatisticsReport, PdmSummaryTable } from '@/api/generated/types.gen'
import type { PdmDocumentKind } from './pdmFilters'
import { pdmRowTotals } from './pdmReport'

export function pdmProjectProfessions(report: PdmStatisticsReport, kind: PdmDocumentKind, scope: string): PdmSummaryTable | undefined {
  if (kind !== 'equipment') return
  const totals = report.summaries[kind]
  if (!totals) return
  const groups = new Map<string, PdmCounts[]>()
  for (const table of report.tables) {
    if (table.kind !== kind) continue
    for (const row of table.rows) {
      // Each category also contains its project subtotal. Count only profession rows.
      if (row.subtotal || !row.group_name) continue
      const entries = groups.get(row.group_name) ?? []
      entries.push(row)
      groups.set(row.group_name, entries)
    }
  }
  if (!groups.size) return
  const category = '设备资料'
  const rows = Array.from(groups, ([name, entries]) => ({
    category, group_name: name, group_id: name, ...pdmRowTotals(entries),
  }))
  return {
    key: kind + ':professions', kind, title: category + '专业汇总', scope_label: scope, group_label: '专业', totals,
    rows: [...rows, { category, group_name: '总计', subtotal: true, ...totals }],
  }
}
