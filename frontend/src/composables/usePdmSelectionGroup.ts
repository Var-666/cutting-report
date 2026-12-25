import { computed, proxyRefs, ref, shallowRef, watch, type ComputedRef } from 'vue'
import { pdmProjectSubset, pdmSelectionTables } from '@/utils/pdmNavigation'
import { pdmReportSource } from '@/api/pdmStatistics'
import { clonePdmFilters, type PdmDocumentKind, type PdmFilters } from '@/utils/pdmFilters'
import { usePdmFilterOptions } from './usePdmFilterOptions'
import { useReportSeries } from './useReportSeries'

export function usePdmSelectionGroup(
  scope: () => PdmFilters,
  kind: () => PdmDocumentKind,
  active: () => boolean,
  projectIds: ComputedRef<string[]>,
) {
  const draft = ref(clonePdmFilters(scope()))
  const applied = shallowRef(clonePdmFilters(scope()))
  const sources = {
    equipment: usePdmFilterOptions(draft, computed(() => active() && kind() === 'equipment'), 'equipment'),
    drawing: usePdmFilterOptions(draft, computed(() => active() && kind() === 'drawing'), 'drawing'),
  }
  const options = computed(() => sources[kind()])
  // Reuse the initial report for subsets. Expanding beyond it needs just one all-project report.
  const reportProjects = computed(() => {
    if (applied.value.groupBy !== 'project' || !projectIds.value.length) return []
    const ids = applied.value.equipment.projects
    const available = new Set(ids)
    return projectIds.value.every(id => available.has(id)) ? ids : []
  })
  const { data: report, loading, error, retry } = useReportSeries(() => {
    const filters = applied.value
    const projects = reportProjects.value
    return pdmReportSource({
      ...filters,
      equipment: { ...filters.equipment, projects },
      drawing: { ...filters.drawing, projects },
    })
  }, () => 0, active)

  const data = computed(() => {
    const result = report.value
    if (result?.group_by !== 'project' || projectIds.value.length === reportProjects.value.length) return result
    return pdmProjectSubset(result, projectIds.value)
  })

  // Changing the document kind alone reuses the project report.
  watch(() => scope().groupBy === 'project' ? JSON.stringify(scope().equipment.projects) : scope(), () => {
    const next = scope()
    if (next.groupBy === 'project') {
      for (const branch of next.documentKinds) draft.value[branch].projects = [...next[branch].projects]
      return
    }
    draft.value = clonePdmFilters(next)
    applied.value = clonePdmFilters(next)
  }, { deep: true })

  function apply(value: PdmFilters) {
    const next = clonePdmFilters(value)
    if (next.groupBy === 'project') {
      // Branch options may omit projects selected from the shared directory.
      for (const branch of next.documentKinds) next[branch].projects = [...projectIds.value]
    }
    applied.value = next
  }
  function reset() {
    draft.value = clonePdmFilters(scope())
    apply(draft.value)
  }
  const tables = computed(() => data.value && applied.value.groupBy === 'profession'
    ? pdmSelectionTables(data.value, draft.value[kind()].projects) : [])
  const totals = computed(() => scope().groupBy === 'project'
    ? data.value?.summaries[kind()] : tables.value[0]?.totals)
  return proxyRefs({ draft, options, data, tables, loading, error, retry, totals, apply, reset })
}
