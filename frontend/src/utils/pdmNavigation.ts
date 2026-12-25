import type { LocationQuery } from 'vue-router'
import { pdmRowTotals } from './pdmReport'
import { reportToday } from '@/api/reportDates'
import type { PdmBranchOptions, PdmStatisticsReport, PdmSummaryTable } from '@/api/generated/types.gen'
import { createPdmFilters, pdmCategoryLabel, pdmDocumentKinds, pdmTypeOptions, type PdmDocumentKind, type PdmOption } from './pdmFilters'

export const openPdmProjectDialog = Symbol('openPdmProjectDialog')

export type PdmDirectory = Record<PdmDocumentKind, PdmBranchOptions | undefined>

export const reportProfessions: readonly string[] = ['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法']

export function pdmNavigationItems(directory: PdmDirectory) {
  const projects = Object.values(directory).flatMap(source => source?.projects ?? [])
  return {
    projects: [...new Map(projects.map(item => [item.value, item])).values()],
    professions: reportProfessions,
  }
}

// Existing tabs can still point to a single document type.
export function pdmNavigationKind(type: LocationQuery['type']) {
  return pdmDocumentKinds.find(kind =>
    kind.label === type || pdmTypeOptions[kind.value].some(option => option.value === type || option.label === type))
}

export function pdmSelection(query: LocationQuery, directory: PdmDirectory) {
  const filters = createPdmFilters()
  filters.endDate = reportToday()
  if (query.project != null) {
    const ids = Array.isArray(query.project) ? query.project : query.project ? [query.project] : []
    const available = new Set(pdmNavigationItems(directory).projects.map(item => item.value))
    const selected = [...new Set(ids.filter((id): id is string => !!id && available.has(id)))]
    if (ids.length && !selected.length) return
    filters.groupBy = 'project'
    for (const { value } of pdmDocumentKinds) filters[value].projects = [...selected]
    return { label: '项目统计', section: '', filters }
  }
  const kind = pdmNavigationKind(query.type)
  if (!kind || typeof query.profession !== 'string' || !reportProfessions.includes(query.profession)) return
  const ids = directory[kind.value]?.professions?.filter(item => item.value && item.label === query.profession).map(item => item.value)
  // Empty filters mean all professions on the API. Never broaden a missing selection.
  if (!ids?.length) return
  filters.documentKinds = [kind.value]
  filters.groupBy = 'profession'
  filters[kind.value].professions = ids
  return { label: kind.label, section: query.profession, filters }
}

export function pdmSelectionTables(report: PdmStatisticsReport, projectIds: string[] = []) {
  const selected = new Set(projectIds)
  return report.tables.map(table => {
    // All-project subtotals include unassigned documents. A selection counts only matching project rows.
    const matching = table.rows.filter(row => !row.subtotal && row.group_id && selected.has(row.group_id))
    const scope = selected.size === 1 && matching[0]?.group_name ? matching[0].group_name : `已选 ${selected.size} 个项目`
    const rows = table.rows
      .filter(row => row.subtotal)
      .map(row => ({
        ...row,
        ...(selected.size ? pdmRowTotals(matching.filter(item => item.category === row.category)) : {}),
        category: pdmCategoryLabel(table.kind, row.category),
        group_name: '',
        group_id: '',
        subtotal: false,
      }))
    return {
      ...table, group_label: null, rows,
      scope_label: selected.size ? table.scope_label + ' · ' + scope : table.scope_label,
      totals: selected.size ? pdmRowTotals(rows) : table.totals,
    }
  })
}

export function pdmProjectSubset(report: PdmStatisticsReport, ids: string[]): PdmStatisticsReport {
  const selected = new Set(ids)
  const tables = report.tables.filter(table => selected.has(table.key.slice((table.kind + ':project:').length)))
  const summaries = { ...report.summaries }
  for (const { value: kind } of pdmDocumentKinds) {
    // Table totals include documents outside the fixed profession rows.
    if (summaries[kind]) summaries[kind] = pdmRowTotals(tables.filter(table => table.kind === kind).map(table => table.totals))
  }
  return { ...report, tables, summaries }
}

export function pdmProjectAxis(report: PdmStatisticsReport | undefined, selected: PdmOption[]): PdmOption[] {
  // Use one axis for both branches, even if a project only has drawings or only equipment.
  if (selected.length || !report) return selected
  return [...new Map(report.tables.map(table => {
    const value = table.key.slice((table.kind + ':project:').length)
    return [value, { value, label: table.scope_label }]
  })).values()]
}

export function pdmProjectCharts(report: PdmStatisticsReport, kind: PdmDocumentKind, selected: PdmOption[]): PdmSummaryTable[] {
  const byProject = new Map(report.tables.map(table => [table.key, table]))
  const projects = pdmProjectAxis(report, selected)
  if (!projects.length) return []

  const empty = pdmRowTotals([])
  const series = projects.map(project => {
    const table = byProject.get(kind + ':project:' + project.value)
    const counts = new Map(table?.rows.filter(row => row.subtotal).map(row => [row.category, row]))
    return { project, counts }
  })
  return pdmTypeOptions[kind].map(({ label: category, category: sourceCategory }) => {
    const rows = series.map(({ project, counts }) => ({
      ...(counts.get(sourceCategory) ?? empty),
      category, group_name: project.label, group_id: project.value, subtotal: false,
    }))
    const totals = pdmRowTotals(rows)
    return {
      kind, key: kind + ':comparison:' + category, title: category,
      scope_label: selected.length ? `已选 ${selected.length} 个项目` : '全部项目', group_label: '项目',
      rows: [...rows, { ...totals, category, group_name: '总计', subtotal: true }], totals,
    }
  })
}
