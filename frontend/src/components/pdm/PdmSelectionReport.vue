<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { useMutation } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { reportAsyncError } from '@/api/browserObservations'
import { session } from '@/state/session'
import { useRoute, useRouter } from 'vue-router'
import { ChartColumn, CircleCheck, Clock3, Files, FolderOpen, Layers } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import PdmProjectDialog from './PdmProjectDialog.vue'
import PdmProjectBadges from './PdmProjectBadges.vue'
import PdmMultiSelect from './PdmMultiSelect.vue'
import PdmProjectCharts from './PdmProjectCharts.vue'
import { pdmProjectPreferenceKey, savePdmProjectPreference } from '@/api/pdmStatistics'
import { usePdmSelectionGroup } from '@/composables/usePdmSelectionGroup'
import { pdmProjectProfessions } from '@/utils/pdmProjectProfessions'
import { formatPdmRate } from '@/utils/pdmReport'
import { pdmNavigationKind } from '@/utils/pdmNavigation'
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
const projectDialogOpen = defineModel<boolean>('projectDialogOpen', { default: false })
const router = useRouter()
const route = useRoute()
const isProject = computed(() => props.filters.groupBy === 'project')
// Serialize writes for the account, while the latest selection immediately drives the report.
const account = session.user?.user_id
const { mutate: save, variables, error: saveError, reset: resetSave } = useMutation({
  mutationKey: pdmProjectPreferenceKey(account),
  scope: { id: 'pdm-project-preference:' + account },
  mutationFn: (ids: string[]) => {
    if (session.user?.user_id !== account) throw new Error('登录账号已变更')
    return savePdmProjectPreference(ids)
  },
}, queryClient)
const projectIds = computed(() => variables.value ?? props.filters.equipment.projects)
const selectedProjects = computed(() => {
  const ids = new Set(projectIds.value)
  return props.projects.filter(project => ids.has(project.value))
})
watch(() => JSON.stringify(props.filters.equipment.projects), () => resetSave())
function selectProjects(ids: string[]) {
  save(ids, {
    // Per-call callbacks only run for the latest mutation while the view is mounted.
    onSuccess({ projects }) {
      emit('projectsSaved', projects)
      router.replace({ name: 'pdm-statistics', query: { project: projects.length ? projects : '', type: route.query.type } })
        .catch(reportAsyncError)
    },
  })
}
const selectionKind = computed<PdmDocumentKind>(() => isProject.value
  ? pdmNavigationKind(route.query.type)?.value ?? 'equipment'
  : props.filters.documentKinds[0] ?? 'equipment')
const visibleFilterFields = computed<PdmFilterField[]>(() => {
  const fields: PdmFilterField[] = selectionKind.value === 'drawing'
    ? ['batches', 'areas', 'classifications', 'responsiblePeople']
    : ['levels', 'areas', 'manufactory', 'responsiblePeople']
  return isProject.value ? fields : ['projects', ...fields]
})
const showProfessions = computed(() => isProject.value && selectionKind.value === 'equipment')
const summary = usePdmSelectionGroup(() => props.filters, () => 'equipment', () => showProfessions.value, projectIds)
const categories = usePdmSelectionGroup(() => props.filters, () => selectionKind.value, () => true, projectIds)
const groups = computed(() => showProfessions.value ? [summary, categories] : [categories])
function removeProject(id: string) {
  selectProjects(projectIds.value.filter(value => value !== id))
}
const professionTable = computed(() => {
  const count = selectedProjects.value.length
  return summary.data && pdmProjectProfessions(summary.data, 'equipment', count ? `已选 ${count} 个项目` : '全部项目')
})
const professionProjects = computed(() => {
  const names = new Map(props.projects.map(item => [item.value, item.label]))
  return categories.draft[selectionKind.value].projects.map(value => ({ value, label: names.get(value) ?? value }))
})
function groupTitle(group: typeof categories) {
  if (group === summary) return '设备资料完成率'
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
      <PdmProjectBadges v-if="selectedProjects.length" :projects="selectedProjects" @remove="removeProject" />
      <Button v-if="projectIds.length" variant="ghost" size="sm" class="text-primary"
        @click="selectProjects([])">清空选择</Button>
      <div class="ml-auto flex shrink-0 items-center gap-2">
        <span class="flex items-center gap-2 text-sm text-muted-foreground"><FolderOpen class="size-4" />项目</span>
        <div class="grid w-56 min-w-0">
          <PdmMultiSelect id="pdm-projects" project-picker align="end" label="选择项目" placeholder="全部项目" :options="projects"
            :model-value="projectIds" @update:model-value="selectProjects">
            <template #action>
              <div class="border-t p-2">
                <Button variant="ghost" size="sm" @click="selectProjects([])">全部项目</Button>
              </div>
            </template>
          </PdmMultiSelect>
        </div>
      </div>
      <PdmProjectDialog v-if="projectDialogOpen" :options="projects" :model-value="projectIds"
        :error="saveError?.message" @update:model-value="selectProjects" @close="projectDialogOpen = false" />
      <p v-if="saveError && !projectDialogOpen" class="w-full text-right text-sm text-destructive" role="alert">
        项目选择保存失败。{{ saveError.message }}
        <Button variant="outline" size="sm" @click="selectProjects(projectIds)">重试</Button>
      </p>
    </header>

    <section v-for="group in groups" :key="group === summary ? 'summary' : 'categories'"
      class="panel pdm-selection min-w-0 overflow-hidden" :aria-label="groupTitle(group)" :aria-busy="group.loading">
      <header class="flex flex-wrap items-center gap-3 px-5 py-3">
        <h2 class="mr-auto flex items-center gap-2 text-base font-semibold">
          <component :is="group === summary ? Layers : ChartColumn" class="size-4 text-primary" />
          {{ groupTitle(group) }}
        </h2>
        <div v-if="!isProject" class="flex min-w-0 flex-1 items-center justify-end gap-2 text-xs text-muted-foreground" aria-live="polite">
          <PdmProjectBadges v-if="professionProjects.length" :projects="professionProjects" readonly class="justify-end py-0" />
          <span v-else>全部项目</span>
          <span v-if="professionProjects.length > 1" class="shrink-0">共 {{ professionProjects.length }} 个项目</span>
        </div>
        <ReportDataStatus :meta="group.data?.meta" status-only />
      </header>
      <PdmFilterBar v-model="group.draft" :aria-label="groupTitle(group) + '筛选'" :kind="selectionKind"
        :visible-fields="visibleFilterFields" :projects="isProject ? undefined : projects" :options="group.options.options.value" :status="group.options.status.value" :busy="group.options.busy.value"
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
        <ReportPanelState v-else-if="!group.tables.length" title="所选区间暂无资料" />
        <article v-for="table in group.tables" v-else :key="table.key" class="min-w-0 px-5 pt-4 pb-3 not-last:border-b">
          <PdmCompletionChart :table="table" opens-details @open-details="openDetails(table, group.data)" />
        </article>
      </template>
    </section>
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
