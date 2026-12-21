import { computed, proxyRefs, ref, shallowRef, watch } from 'vue'
import { pdmReportSource } from '@/api/pdmStatistics'
import { clonePdmFilters, type PdmDocumentKind, type PdmFilters } from '@/utils/pdmFilters'
import { usePdmFilterOptions } from './usePdmFilterOptions'
import { useReportSeries } from './useReportSeries'

export function usePdmSelectionGroup(
  scope: () => PdmFilters,
  kind: () => PdmDocumentKind,
  active: () => boolean,
) {
  const draft = ref(clonePdmFilters(scope()))
  const applied = shallowRef(clonePdmFilters(scope()))
  const sources = {
    equipment: usePdmFilterOptions(draft, computed(() => active() && kind() === 'equipment'), 'equipment'),
    drawing: usePdmFilterOptions(draft, computed(() => active() && kind() === 'drawing'), 'drawing'),
  }
  const options = computed(() => sources[kind()])
  const { data, loading, error, retry } = useReportSeries(() => pdmReportSource(applied.value), () => 0, active)

  // Changing the document kind alone reuses the project report.
  watch(() => scope().groupBy === 'project' ? JSON.stringify(scope().equipment.projects) : scope(), () => {
    const next = clonePdmFilters(scope())
    if (next.groupBy === 'project') {
      next.startDate = applied.value.startDate
      next.endDate = applied.value.endDate
    }
    draft.value = clonePdmFilters(next)
    applied.value = next
  }, { deep: true })

  function apply(value: PdmFilters) {
    const next = clonePdmFilters(value)
    if (next.groupBy === 'project') {
      // A branch's options may omit projects selected in the shared directory.
      for (const branch of next.documentKinds) next[branch].projects = [...scope()[branch].projects]
    }
    applied.value = next
  }
  function reset() {
    draft.value = clonePdmFilters(scope())
    apply(draft.value)
  }
  const totals = computed(() => scope().groupBy === 'project'
    ? data.value?.summaries[kind()] : data.value?.tables[0]?.totals)
  return proxyRefs({ draft, options, data, loading, error, retry, totals, apply, reset })
}
