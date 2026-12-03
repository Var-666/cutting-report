import { computed, onScopeDispose, shallowRef, watch } from 'vue'
import type { Ref } from 'vue'
import { getPdmOptions } from '../api/pdmStatistics'
import type { PdmBranchOptions } from '../api/generated/types.gen'
import { pollReportUpdates } from '../api/reportRequests'
import { clonePdmFilters, pdmFilterFields } from '../utils/pdmFilters'
import type { PdmDocumentKind, PdmFilterOptions, PdmFilters } from '../utils/pdmFilters'

export function usePdmFilterOptions(draft: Ref<PdmFilters>, visible: Ref<boolean>, kind: PdmDocumentKind) {
  const lastOptions = shallowRef<{ scope: string; value: PdmBranchOptions }>()
  const status = shallowRef<'loading' | 'ready' | 'error'>('loading')
  const error = shallowRef('')
  const busy = shallowRef(false)
  const revision = shallowRef(0)
  let previousScope: string | undefined
  let previousRevision = 0
  const scope = () => {
    const branch = draft.value[kind]
    return JSON.stringify([branch.types, branch.projects, branch.professions])
  }
  const options = computed<PdmFilterOptions>(() => lastOptions.value?.scope === scope()
    ? { [kind]: lastOptions.value.value } : {})
  const projects = computed(() => lastOptions.value?.value.projects)
  let preload: AbortController | undefined
  async function prepare() {
    preload?.abort()
    const controller = new AbortController()
    preload = controller
    try {
      await getPdmOptions(kind, clonePdmFilters(draft.value)[kind], controller.signal)
    } catch (caught) {
      if (!controller.signal.aborted) error.value = caught instanceof Error ? caught.message : String(caught)
    } finally {
      if (preload === controller) preload = undefined
    }
  }
  onScopeDispose(() => preload?.abort())
  watch(() => JSON.stringify([visible.value, scope(), revision.value]), async (_, __, onCleanup) => {
    if (!visible.value) { previousScope = undefined; return }
    const controller = new AbortController()
    busy.value = false
    const loadingTimer = setTimeout(() => { busy.value = true }, 150)
    function finishLoading() { clearTimeout(loadingTimer); busy.value = false }
    onCleanup(() => { finishLoading(); controller.abort() })
    status.value = 'loading'
    error.value = ''
    const requestedScope = scope()
    const mode = revision.value !== previousRevision ? 'refresh' : 'read'
    previousRevision = revision.value
    try {
      const submitted = clonePdmFilters(draft.value)[kind]
      function apply(result: PdmBranchOptions) {
        if (controller.signal.aborted) return
        const next = clonePdmFilters(draft.value)
        const branch = next[kind]
        branch.projects = branch.projects.filter(id => result.projects?.some(option => option.value === id))
        branch.professions = branch.professions.filter(id => result.professions?.some(option => option.value === id))
        for (const { key } of pdmFilterFields[kind]) {
          if (key === 'types' || key === 'projects' || key === 'professions' || key === 'responsiblePeople') continue
          const available = new Set(result[key]?.map(option => option.value))
          branch[key] = branch[key].filter(value => available.has(value))
        }
        if (previousScope === requestedScope && branch.responsiblePeople !== null) {
          const people = new Set(result.responsible_people?.map(option => option.value))
          branch.responsiblePeople = branch.responsiblePeople.filter(value => people.has(value))
        } else {
          branch.responsiblePeople = null
        }
        previousScope = requestedScope
        lastOptions.value = { scope: requestedScope, value: result }
        draft.value = next
        finishLoading()
        status.value = 'ready'
      }
      const result = await getPdmOptions(kind, submitted, controller.signal, { mode })
      apply(result)
      await pollReportUpdates(result, () => getPdmOptions(kind, submitted, controller.signal, { mode: 'poll' }), apply, controller.signal)
    } catch (caught) {
      if (controller.signal.aborted) return
      error.value = caught instanceof Error ? caught.message : String(caught)
      status.value = 'error'
      finishLoading()
    }
  }, { immediate: true })
  return { options, projects, status, busy, error, prepare, retry: () => { revision.value++ } }
}
