import type { LocationQuery } from 'vue-router'
import { pdmRowTotals } from './pdmReport'
import { reportToday } from '@/api/reportDates'
import type { PdmBranchOptions, PdmStatisticsReport, PdmSummaryTable } from '@/api/generated/types.gen'
import { createPdmFilters, pdmDocumentKinds, pdmTypeOptions, type PdmDocumentKind, type PdmOption } from './pdmFilters'

export type PdmDirectory = Record<PdmDocumentKind, PdmBranchOptions | undefined>

export function pdmNavigationItems(directory: PdmDirectory) {
  const sources = Object.values(directory)
  const projects = sources.flatMap(source => source?.projects ?? [])
  const professions = sources.flatMap(source => source?.professions ?? []).filter(item => item.value && item.label !== '未填写')
  return {
    projects: [...new Map(projects.map(item => [item.value, item])).values()],
    professions: [...new Set(professions.map(item => item.label))],
  }
}

// Existing tabs can still point to a single document type.
export function pdmNavigationKind(type: LocationQuery['type']) {
  return pdmDocumentKinds.find(kind =>
    kind.label === type || pdmTypeOptions[kind.value].some(option => option.value === type))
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
  if (!kind || typeof query.profession !== 'string') return
  const ids = directory[kind.value]?.professions?.filter(item => item.value && item.label === query.profession).map(item => item.value)
  // Empty filters mean all professions on the API. Never broaden a missing selection.
  if (!ids?.length) return
  filters.documentKinds = [kind.value]
  filters.groupBy = 'profession'
  filters[kind.value].professions = ids
  return { label: kind.label, section: query.profession, filters }
}

const equipmentLabels: Record<string, string> = {
  '技术协议-按设备计': '设备技术协议-按设备统计',
  '技术协议-按协议计': '设备技术协议-按单协议统计',
  '设备认可图': '设备认可资料',
}

export function pdmSelectionTables(report: PdmStatisticsReport, project?: PdmOption) {
  return report.tables.map(table => {
    // Category subtotals include unassigned documents. Only use project rows for a single ship.
    const rows = table.rows
      .filter(row => project ? !row.subtotal && row.group_id === project.value : row.subtotal)
      .map(row => ({
        ...row,
        category: table.kind === 'equipment' ? equipmentLabels[row.category] ?? row.category : row.category,
        group_name: '',
        group_id: '',
        subtotal: false,
      }))
    return {
      ...table, group_label: null, rows,
      scope_label: project ? table.scope_label + ' · ' + project.label : table.scope_label,
      totals: project ? pdmRowTotals(rows) : table.totals,
    }
  })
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
    const counts = new Map(table?.rows.filter(row => row.subtotal).map(row =>
      [kind === 'equipment' ? equipmentLabels[row.category] ?? row.category : row.category, row]))
    return { project, counts }
  })
  return pdmTypeOptions[kind].map(({ label: category }) => {
    const rows = series.map(({ project, counts }) => ({
      ...(counts.get(category) ?? empty),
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
