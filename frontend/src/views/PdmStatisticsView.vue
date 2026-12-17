<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'

import { computed, watch, shallowRef } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import PdmCompletionCards from '../components/pdm/PdmCompletionCards.vue'
import PdmReportPanel from '../components/pdm/PdmReportPanel.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import { pdmOverviewSource, pdmReportSource } from '../api/pdmStatistics'
import { useReportSeries } from '../composables/useReportSeries'
import type { PdmOverviewReport, PdmStatisticsReport } from '../api/generated/types.gen'
import { createPdmFilters, pdmDocumentKinds, pdmPreferences } from '../utils/pdmFilters'
import type { PdmDocumentKind, PdmFilters } from '../utils/pdmFilters'
import { pdmReportRegion, pdmReportSections } from '../utils/pdmReport'
import type { PdmReportRegion } from '../utils/pdmReport'
import { createStorage } from '../utils/storage'
import { session } from '../state/session'

const storage = createStorage<{ selection: unknown }>('local', `cutting:pdm:${session.user?.user_id || ''}:`)
const initialFilters = createPdmFilters(storage.get('selection'))
const { data: overview, loading: overviewLoading, error: overviewError, retry: loadOverview } =
  useReportSeries<PdmOverviewReport>(pdmOverviewSource, () => 0, () => true)
const { data: panels, loading: panelsLoading, error: panelsError, retry: loadPanels } =
  useReportSeries<PdmStatisticsReport>(() => pdmReportSource(initialFilters), () => 0, () => true)
const regions = shallowRef<PdmReportRegion[]>([])
const activeKind = shallowRef<PdmDocumentKind>('equipment')
const visibleRegions = computed(() => regions.value.filter(region => region.section.kind === activeKind.value))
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
  <section class="pdm-page">
    <header class="page-heading"><h1 class="page-heading__title">CSS资料统计</h1></header>
    <PdmCompletionCards :overview="overview ?? null" :loading="overviewLoading" :active-kind="activeKind" @select="activeKind = $event" />
    <ReportDataStatus v-if="!overviewError" :meta="overview?.meta" :busy="overviewLoading" @refresh="loadOverview()" />
    <NAlert v-if="overviewError && !sharedFailure" type="error" title="全部数据统计加载失败">{{ overviewError }}<NButton size="small" :loading="overviewLoading" @click="loadOverview()">重试</NButton></NAlert>
    <ReportPanelState v-if="panelsLoading && !regions.length" type="loading" title="正在读取当月统计数据" />
    <ReportPanelState v-else-if="panelsError && !regions.length" type="error" title="统计查询失败" :message="panelsError" action-label="重新查询" @action="sharedFailure ? retryBoth() : loadPanels()" />
    <NAlert v-if="panelsError && regions.length" type="error" title="统计更新失败">{{ panelsError }}，原表格与图表已保留。<NButton size="small" @click="loadPanels()">重试</NButton></NAlert>
    <section v-if="regions.length" class="pdm-page__tables" :aria-label="`${activeKindLabel}统计`">
      <h2>{{ activeKindLabel }}统计</h2>
      <PdmReportPanel v-for="region in visibleRegions" :key="region.section.key" :region="region" @update="updateRegion" @remember="remember" />
    </section>
  </section>
</template>

<style scoped>
.pdm-page{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-4);padding-block:var(--space-4)}
.pdm-page__tables{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-6)}
.pdm-page__tables h2{margin:0;color:var(--text-color-1);font-size:var(--font-section-title);font-weight:600}
</style>
