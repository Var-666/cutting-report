<script setup lang="ts">
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { reportAsyncError } from '../api/browserObservations.ts'

import { computed, onUnmounted, watch, shallowRef } from 'vue'
import PdmCompletionCards from '../components/pdm/PdmCompletionCards.vue'
import PdmReportPanel from '../components/pdm/PdmReportPanel.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import { useRoute, useRouter } from 'vue-router'
import { useEventBus } from '@vueuse/core'
import { useIsMutating, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import PdmSelectionReport from '@/components/pdm/PdmSelectionReport.vue'
import { openPdmProjectDialog, pdmNavigationItems, pdmSelection } from '@/utils/pdmNavigation'
import { getPdmProjectPreference, pdmOptionsSource, pdmProjectPreferenceKey, pdmOverviewSource, pdmReportSource } from '../api/pdmStatistics'
import { useReportSeries } from '../composables/useReportSeries'
import type { PdmOverviewReport, PdmStatisticsReport } from '../api/generated/types.gen'
import { createPdmFilters, pdmDocumentKinds, pdmPreferences } from '../utils/pdmFilters'
import type { PdmDocumentKind, PdmFilters } from '../utils/pdmFilters'
import { pdmReportRegion, pdmReportSections } from '../utils/pdmReport'
import type { PdmReportRegion } from '../utils/pdmReport'
import { createStorage } from '../utils/storage'
import { session } from '../state/session'

const route = useRoute()
const router = useRouter()
const projectDialogOpen = shallowRef(false)
useEventBus<void>(openPdmProjectDialog).on(() => { projectDialogOpen.value = true })
const isOverview = computed(() => route.query.profession == null && route.query.project == null)
const empty = createPdmFilters()
const equipment = useReportSeries(() => pdmOptionsSource('equipment', empty.equipment), () => 0, () => true)
const drawing = useReportSeries(() => pdmOptionsSource('drawing', empty.drawing), () => 0, () => true)
const directory = computed(() => ({ equipment: equipment.data.value, drawing: drawing.data.value }))
const items = computed(() => pdmNavigationItems(directory.value))
const directoryError = computed(() => equipment.error.value || drawing.error.value)
const directoryLoading = computed(() => !equipment.data.value || !drawing.data.value)
watch(
  () => route.query.profession,
  profession => {
    if (profession === '') {
      router.replace({
        name: 'pdm-statistics',
        query: { profession: items.value.professions[0], type: route.query.type || '设备资料' },
      }).catch(reportAsyncError)
    }
  },
  { immediate: true },
)
// Explicit project links override the account default without modifying it.
const restoreProjects = computed(() => route.query.project === '')
const preferenceKey = computed(() => pdmProjectPreferenceKey(session.user?.user_id))
// A save can outlive the project page. Wait for the account's last queued write before restoring.
const savingProjects = useIsMutating({ mutationKey: preferenceKey }, queryClient)
const { data: preference, isPending: restoring, error: preferenceError, refetch: retryPreference } = useQuery({
  queryKey: preferenceKey,
  enabled: computed(() => restoreProjects.value && !savingProjects.value),
  queryFn: ({ signal }) => getPdmProjectPreference(signal),
}, queryClient)
// The statistics view stays mounted when switching to a profession or the overview.
watch(() => route.query.project == null, leftProjects => {
  if (leftProjects) queryClient.resetQueries({ queryKey: preferenceKey.value }).catch(reportAsyncError)
}, { flush: 'post' })
onUnmounted(() => queryClient.removeQueries({ queryKey: preferenceKey.value, type: 'inactive' }))
function projectsSaved(projects: string[]) {
  queryClient.setQueryData(preferenceKey.value, { projects })
}
const savedProjects = computed(() => {
  if (!restoreProjects.value || !preference.value) return []
  const available = new Set(items.value.projects.map(project => project.value))
  return preference.value.projects.filter(id => available.has(id))
})
const selection = computed(() => {
  if (isOverview.value) return
  const query = savedProjects.value.length ? { ...route.query, project: savedProjects.value } : route.query
  return pdmSelection(query, directory.value)
})
function retryDirectory() {
  for (const source of [equipment, drawing]) if (source.error.value) source.retry().catch(reportAsyncError)
}

const storage = createStorage<{ selection: unknown }>('local', `cutting:pdm:${session.user?.user_id || ''}:`)
const initialFilters = createPdmFilters(storage.get('selection'))
const { data: overview, loading: overviewLoading, error: overviewError, retry: loadOverview } =
  useReportSeries<PdmOverviewReport>(pdmOverviewSource, () => 0, () => isOverview.value)
const { data: panels, loading: panelsLoading, error: panelsError, retry: loadPanels } =
  useReportSeries<PdmStatisticsReport>(() => pdmReportSource(initialFilters), () => 0, () => isOverview.value)
const regions = shallowRef<PdmReportRegion[]>([])
const activeKind = shallowRef<PdmDocumentKind>('equipment')
const activeRegion = computed(() => regions.value.find(region => region.section.kind === activeKind.value))
const activeKindLabel = computed(() => pdmDocumentKinds.find(kind => kind.value === activeKind.value)?.label)
const edited = new Set<string>()
watch(panels, value => {
  if (!value) return
  regions.value = pdmReportSections.map((section, index) => edited.has(section.key)
    ? regions.value[index] : pdmReportRegion(section, initialFilters, value))
}, { immediate: true })

function updateRegion(replacement: PdmReportRegion) {
  edited.add(replacement.section.key)
  regions.value = regions.value.map(region => region.section.key === replacement.section.key ? replacement : region)
}
function remember(filters: PdmFilters) {
  const saved = createPdmFilters(storage.get('selection'))
  for (const kind of filters.documentKinds) {
    saved[kind].projects = [...filters[kind].projects]
    saved[kind].professions = [...filters[kind].professions]
  }
  storage.set('selection', pdmPreferences(saved))
}
const sharedFailure = computed(() => !regions.value.length && overviewError.value && overviewError.value === panelsError.value)
function retryBoth() {
  loadOverview().catch(reportAsyncError)
  loadPanels().catch(reportAsyncError)
}
</script>

<template>
  <section v-if="isOverview" class="pdm-page">
    <h1 class="sr-only">CSS资料总览</h1>
    <PdmCompletionCards :overview="overview ?? null" :loading="overviewLoading" :active-kind="activeKind" @select="activeKind = $event" />
    <ReportDataStatus v-if="!overviewError" :meta="overview?.meta" :busy="overviewLoading" @refresh="loadOverview()" />
    <FeedbackAlert v-if="overviewError && !sharedFailure" severity="error" title="全部数据统计加载失败">{{ overviewError }}<Button size="sm" variant="outline" :loading="overviewLoading" @click="loadOverview()">重试</Button></FeedbackAlert>
    <ReportPanelState v-if="panelsLoading && !regions.length" type="loading" title="正在读取当月统计数据" />
    <ReportPanelState v-else-if="panelsError && !regions.length" type="error" title="统计查询失败" :message="panelsError" action-label="重新查询" @action="sharedFailure ? retryBoth() : loadPanels()" />
    <FeedbackAlert v-if="panelsError && regions.length" severity="error" title="统计更新失败">{{ panelsError }}，原表格与图表已保留。<Button size="sm" variant="outline" @click="loadPanels()">重试</Button></FeedbackAlert>
    <section v-if="activeRegion" class="pdm-page__tables" :aria-label="`${activeKindLabel}统计`">
      <h2>{{ activeKindLabel }}统计</h2>
      <PdmReportPanel :key="activeRegion.section.key" :region="activeRegion" @update="updateRegion" @remember="remember" />
    </section>
  </section>
  <ReportPanelState v-else-if="directoryError" class="pdm-state-card" type="error" title="资料目录加载失败" :message="directoryError" action-label="重试" @action="retryDirectory" />
  <ReportPanelState v-else-if="directoryLoading" class="pdm-state-card" type="loading" title="正在读取资料目录" />
  <ReportPanelState v-else-if="restoreProjects && restoring" class="pdm-state-card" type="loading" title="正在读取已选项目" />
  <ReportPanelState v-else-if="restoreProjects && preferenceError" class="pdm-state-card" type="error" title="已选项目读取失败"
    :message="preferenceError.message" action-label="重试" @action="retryPreference()" />
  <template v-else-if="selection">
    <p v-if="restoreProjects && preference && savedProjects.length < preference.projects.length" class="mb-3 text-sm text-muted-foreground" role="status">
      上次选择的部分项目已不在资料目录中，当前显示{{ savedProjects.length ? '其余已选项目' : '全部项目' }}。
    </p>
    <PdmSelectionReport :key="`${selection.filters.documentKinds[0]}:${selection.filters.groupBy}:${selection.label}`" v-bind="selection"
      :projects="selection.filters.groupBy === 'project' ? items.projects : directory[selection.filters.documentKinds[0]]?.projects ?? []"
      v-model:project-dialog-open="projectDialogOpen" @projects-saved="projectsSaved" />
  </template>
  <ReportPanelState v-else class="pdm-state-card" title="当前项目或专业没有对应资料" message="请从上方选择其他项目、专业或资料类型。" />
</template>

<style scoped>
.pdm-page{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-4)}
.pdm-page > .report-panel-state,
.pdm-state-card { border-radius:var(--report-panel-radius); border:1px solid var(--surface-edge); box-shadow:var(--surface-shadow); }
.pdm-page__tables{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-6)}
.pdm-page__tables h2{margin:0;color:var(--text-color-1);font-size:var(--font-section-title);font-weight:600}
</style>
