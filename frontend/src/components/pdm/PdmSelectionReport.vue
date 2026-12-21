<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ChartColumn, CircleCheck, Clock3, Files, FolderOpen, Layers } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import PdmProjectBadges from './PdmProjectBadges.vue'
import PdmMultiSelect from './PdmMultiSelect.vue'
import PdmProfessionProject from './PdmProfessionProject.vue'
import PdmProjectCharts from './PdmProjectCharts.vue'
import { savePdmProjectPreference } from '@/api/pdmStatistics'
import { usePdmSelectionGroup } from '@/composables/usePdmSelectionGroup'
import { pdmProjectProfessions } from '@/utils/pdmProjectProfessions'
import { formatPdmRate } from '@/utils/pdmReport'
import { pdmNavigationKind, pdmProjectAxis, pdmSelectionTables } from '@/utils/pdmNavigation'
import type { PdmDocumentKind, PdmFilterField, PdmFilters, PdmOption } from '@/utils/pdmFilters'
import PdmFilterBar from './PdmFilterBar.vue'
import ReportHeading from '@/components/reports/ReportHeading.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import PdmCompletionChart from './PdmCompletionChart.vue'
import PdmSummaryTable from './PdmSummaryTable.vue'
import type { PdmStatisticsReport, PdmSummaryTable as PdmSummaryTableData } from '@/api/generated/types.gen'

const props = defineProps<{ label: string; section: string; filters: PdmFilters; projects: PdmOption[] }>()
const emit = defineEmits<{ projectsSaved: [projects: string[]] }>()
const router = useRouter()
const route = useRoute()
const isProject = computed(() => props.filters.groupBy === 'project')
const pickerOpen = shallowRef(false)
const pendingProjects = shallowRef<string[]>([])
const selectedProjects = computed(() => {
  const ids = new Set(props.filters.equipment.projects)
  return props.projects.filter(project => ids.has(project.value))
})
const saving = shallowRef(false)
const saveError = shallowRef('')
async function confirmProjects(ids: string[]) {
  if (saving.value) return
  const path = route.fullPath
  saving.value = true
  saveError.value = ''
  try {
    const { projects } = await savePdmProjectPreference(ids)
    emit('projectsSaved', projects)
    if (path !== route.fullPath) return
    pickerOpen.value = false
    await router.push({ name: 'pdm-statistics', query: { project: projects.length ? projects : '', type: route.query.type } })
  } catch (error) {
    saveError.value = error instanceof Error ? error.message : String(error)
  } finally {
    saving.value = false
  }
}
const selectionKind = computed<PdmDocumentKind>(() => isProject.value
  ? pdmNavigationKind(route.query.type)?.value ?? 'equipment'
  : props.filters.documentKinds[0] ?? 'equipment')
const visibleFilterFields = computed<PdmFilterField[]>(() => selectionKind.value === 'equipment'
  ? ['levels', 'areas', 'manufactory', 'responsiblePeople']
  : ['batches', 'areas', 'classifications', 'responsiblePeople'])
const showProfessions = computed(() => isProject.value && selectionKind.value === 'equipment')
const summary = usePdmSelectionGroup(() => props.filters, () => 'equipment', () => showProfessions.value)
const categories = usePdmSelectionGroup(() => props.filters, () => selectionKind.value, () => true)
const groups = computed(() => showProfessions.value ? [summary, categories] : [categories])
const previewProjects = computed(() => {
  if (!pickerOpen.value) return pdmProjectAxis(categories.data, selectedProjects.value)
  const pending = new Set(pendingProjects.value)
  if (pending.size) return props.projects.filter(item => pending.has(item.value))
  return selectedProjects.value.length ? props.projects : pdmProjectAxis(categories.data, [])
})
function removeProject(id: string) {
  if (saving.value) return
  const ids = previewProjects.value.filter(item => item.value !== id).map(item => item.value)
  if (pickerOpen.value) pendingProjects.value = ids
  else return confirmProjects(ids)
}
const professionTable = computed(() => {
  const count = selectedProjects.value.length
  return summary.data && pdmProjectProfessions(summary.data, 'equipment', count ? `已选 ${count} 个项目` : '全部项目')
})
const tables = computed(() => categories.data && !isProject.value ? pdmSelectionTables(categories.data) : [])
function groupTitle(group: typeof categories) {
  if (group === summary) return '设备资料专业汇总'
  return isProject.value ? '各项目分类对比' : '按资料类型统计'
}
const details = shallowRef<{ table: PdmSummaryTableData; start: string; end: string } | null>(null)
const dialogTitle = computed(() => {
  if (!details.value) return ''
  const { table } = details.value
  return `${table.scope_label} · ${isProject.value ? table.title : props.label + '汇总'}`
})
function openDetails(table: PdmSummaryTableData, report: PdmStatisticsReport) {
  details.value = { table, start: report.start_date, end: report.end_date }
}
</script>

<template>
  <section class="grid min-w-0 grid-cols-1 gap-4 [--panel-stack-gap:0px]">
    <header class="page-heading">
      <ReportHeading kind="drawings" :line-name="section">{{ label }}</ReportHeading>
    </header>
    <header v-if="isProject" class="panel flex flex-wrap items-center gap-3 px-5 py-3">
      <PdmProjectBadges :projects="previewProjects" :disabled="saving" @remove="removeProject" />
      <div class="ml-auto flex shrink-0 items-center gap-2">
        <span class="flex items-center gap-2 text-sm text-muted-foreground"><FolderOpen class="size-4" />项目</span>
        <div class="grid w-56 min-w-0">
          <PdmMultiSelect id="pdm-projects" project-picker align="end" label="选择项目" placeholder="全部项目" :options="projects"
            :open="pickerOpen" :disabled="saving && !pickerOpen" :model-value="pickerOpen ? pendingProjects : filters.equipment.projects"
            @update:open="show => { pickerOpen = show; pendingProjects = [...filters.equipment.projects] }"
            @update:model-value="values => { if (!saving) pendingProjects = values }">
            <template #action>
              <div class="flex items-center justify-between gap-2 border-t p-2">
                <Button variant="ghost" size="sm" :disabled="saving" @click="pendingProjects = []">全部项目</Button>
                <Button size="sm" :loading="saving" @click="confirmProjects(pendingProjects)">确定{{ pendingProjects.length ? `（${pendingProjects.length}）` : '' }}</Button>
              </div>
            </template>
          </PdmMultiSelect>
        </div>
      </div>
      <p v-if="saveError" class="w-full text-right text-sm text-destructive" role="alert">项目选择保存失败，请重试。{{ saveError }}</p>
    </header>

    <section v-for="group in groups" :key="group === summary ? 'summary' : 'categories'"
      class="panel pdm-selection min-w-0 overflow-hidden" :aria-label="groupTitle(group)" :aria-busy="group.loading">
      <header class="flex flex-wrap items-center gap-3 px-5 py-3">
        <h2 class="mr-auto flex items-center gap-2 text-base font-semibold">
          <component :is="group === summary ? Layers : ChartColumn" class="size-4 text-primary" />
          {{ groupTitle(group) }}
        </h2>
        <ReportDataStatus :meta="group.data?.meta" status-only />
      </header>
      <PdmFilterBar v-model="group.draft" :aria-label="groupTitle(group) + '筛选'" :kind="selectionKind"
        :visible-fields="visibleFilterFields" :options="group.options.options.value" :status="group.options.status.value" :busy="group.options.busy.value"
        :error="group.options.error.value" :querying="group.loading" @submit="group.apply" @retry="group.options.retry" @reset="group.reset" />

      <ReportPanelState v-if="group.error" type="error" title="统计查询失败" :message="group.error" action-label="重新查询" @action="group.retry()" />
      <ReportPanelState v-else-if="!group.data" type="loading" class="min-h-96" title="正在读取资料统计" />
      <template v-else>
        <dl v-if="group.totals" class="grid grid-cols-3 px-5 pt-5 divide-x text-muted-foreground tabular-nums">
          <div class="pdm-metric">
            <dt><Files />已完成</dt>
            <dd>{{ group.totals.completed }} <span class="text-sm font-normal text-muted-foreground">/ {{ group.totals.total }}</span></dd>
          </div>
          <div class="pdm-metric">
            <dt><Clock3 class="text-emerald-600 dark:text-emerald-400" />按时完成率</dt>
            <dd>{{ formatPdmRate(group.totals.on_time_rate) }}</dd>
          </div>
          <div class="pdm-metric">
            <dt><CircleCheck class="text-primary" />总完成率</dt>
            <dd>{{ formatPdmRate(group.totals.total_rate) }}</dd>
          </div>
        </dl>
        <div v-if="group === summary" class="pdm-professions overflow-x-auto px-5 py-3">
          <PdmCompletionChart v-if="professionTable" :table="professionTable" detail opens-details
            :style="{ minWidth: ((professionTable.rows.length - 1) * 100 + 96) + 'px' }"
            @open-details="openDetails(professionTable, group.data)" />
          <ReportPanelState v-else title="所选区间暂无专业资料" />
        </div>
        <PdmProjectCharts v-else-if="isProject" :kind="selectionKind" :report="group.data"
          :selected="selectedProjects" @open-details="openDetails($event, group.data)" />
        <ReportPanelState v-else-if="!tables.length" title="所选区间暂无资料" />
        <article v-for="table in tables" v-else :key="table.key" class="min-w-0 px-5 pt-4 pb-3 not-last:border-b">
          <PdmCompletionChart :table="table" opens-details @open-details="openDetails(table, group.data)" />
        </article>
      </template>
    </section>
    <PdmProfessionProject v-if="filters.groupBy === 'profession' && selectionKind === 'equipment'"
      :key="section" :filters="filters" :projects="projects" @open-details="openDetails" />
    <AppDialog :model-value="Boolean(details)" :title="dialogTitle"
      :style="{ width: 'min(1180px, var(--overlay-width-roomy))' }"
      :content-style="{ maxHeight: 'var(--dialog-body-limit)', overflowY: 'auto' }"
      @update:model-value="show => { if (!show) details = null }">
      <PdmSummaryTable v-if="details" :key="details.table.key" :table="details.table"
        class="pdm-selection-summary"
        :start-date="details.start" :end-date="details.end" queried />
    </AppDialog>
  </section>
</template>

<style scoped>
.pdm-selection { container: pdm-selection / inline-size; }
.pdm-professions :deep(.report-chart) { height: 300px; }
.pdm-selection-summary :deep(.pdm-summary) { min-width: 840px; }
.pdm-selection-summary :deep(.pdm-summary__category) { width: 220px; }
.pdm-metric { display: grid; justify-items: center; padding-inline: clamp(.5rem, 2cqi, 2rem); }
.pdm-metric dt { display: flex; align-items: center; gap: .5rem; font-size: .8125rem; }
.pdm-metric dt :deep(svg) { width: 1rem; height: 1rem; }
.pdm-metric dd { margin-top: .25rem; color: var(--foreground); font-size: clamp(1.125rem, 2.25cqi, 1.625rem); font-weight: 600; line-height: 1.25; }
</style>
