<script setup lang="ts">
import { ChartColumn } from '@lucide/vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import PdmChartTable from './PdmChartTable.vue'
import PdmFilterBar from './PdmFilterBar.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import { getPdmReport, pdmReportSource } from '../../api/pdmStatistics'
import { pollReportUpdates, type ReportReadMode } from '../../api/reportRequests'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import { usePdmFilterOptions } from '../../composables/usePdmFilterOptions'
import { clonePdmFilters, createPdmFilters } from '../../utils/pdmFilters'
import { pdmReportRegion } from '../../utils/pdmReport'
import type { PdmReportRegion } from '../../utils/pdmReport'
import type { PdmFilters } from '../../utils/pdmFilters'

const props = defineProps<{ region: PdmReportRegion }>()
const emit = defineEmits<{ update: [region: PdmReportRegion]; remember: [filters: PdmFilters] }>()
const draft = ref(clonePdmFilters(props.region.filters))
const querying = shallowRef(false)
const preparing = shallowRef(false)
const queryError = shallowRef('')
let reportController: AbortController | undefined
const { options, projects, status, busy, error, retry } = usePdmFilterOptions(draft, ref(true), props.region.section.kind)

function resetFilters() {
  const defaults = createPdmFilters()
  defaults.documentKinds = [props.region.section.kind]
  draft.value = defaults
  return query(defaults)
}

async function query(filters: PdmFilters, mode: ReportReadMode = 'read') {
  const submitted = clonePdmFilters(filters)
  submitted.documentKinds = [props.region.section.kind]
  submitted.groupBy = props.region.section.groupBy
  reportController?.abort()
  const controller = new AbortController()
  reportController = controller
  querying.value = true
  preparing.value = false
  queryError.value = ''
  try {
    const result = await getPdmReport(submitted, controller.signal, {
      mode,
      onPreparing: () => { if (controller === reportController) preparing.value = true },
    })
    if (controller !== reportController) return
    const region = pdmReportRegion(props.region.section, submitted, result)
    querying.value = false
    emit('remember', submitted)
    emit('update', region)
    void pollReportUpdates(result, pdmReportSource(submitted), value => {
      if (controller === reportController) emit('update', pdmReportRegion(props.region.section, submitted, value))
    }, controller.signal).catch(caught => {
      if (controller === reportController && !controller.signal.aborted) queryError.value = caught instanceof Error ? caught.message : String(caught)
    })
  } catch (caught) {
    if (controller !== reportController || controller.signal.aborted) return
    queryError.value = caught instanceof Error ? caught.message : String(caught)
  } finally {
    if (controller === reportController) {
      querying.value = false
      preparing.value = false
    }
  }
}
onBeforeUnmount(() => { reportController?.abort(); reportController = undefined })
</script>

<template>
  <section class="panel pdm-report-panel min-w-0 overflow-hidden" :aria-label="region.section.title" :aria-busy="querying">
    <header class="flex flex-wrap items-center gap-3 px-5 py-3">
      <h3 class="mr-auto flex items-center gap-2 text-base font-semibold">
        <ChartColumn class="size-4 text-primary" />{{ region.section.title }}
      </h3>
      <span v-if="region.panel" class="text-xs text-muted-foreground tabular-nums">
        {{ region.panel.table.scope_label }} · {{ region.filters.dateBasis === 'actual' ? '实际日期' : '计划日期' }} ·
        {{ region.filters.startDate }} ～ {{ region.filters.endDate }}
      </span>
      <ReportDataStatus :meta="region.meta" :busy="querying" @refresh="query(region.filters, 'refresh')" />
    </header>
    <PdmFilterBar v-model="draft" :aria-label="region.section.title + '筛选'" :kind="region.section.kind"
      :options="options" :projects="projects" :status="status" :busy="busy" :error="error" :querying="querying"
      @submit="value => query(value, queryError ? 'refresh' : 'read')" @reset="resetFilters" @retry="retry" />
    <p v-if="preparing" class="px-5 pt-3 text-sm text-muted-foreground" role="status">后台正在准备统计数据</p>
    <FeedbackAlert v-if="queryError" severity="error" title="统计更新未完成">{{ queryError }}，原表格与图表已保留。</FeedbackAlert>
    <PdmChartTable v-if="region.panel" :panel="region.panel" />
    <ReportPanelState v-else :type="querying ? 'loading' : 'empty'"
      :title="querying ? '正在读取本表数据' : '当前筛选范围暂无数据'" message="可以调整筛选条件后重新查询。" />
  </section>
</template>

<style scoped>
.pdm-report-panel { container: pdm-selection / inline-size; margin: 0; }
</style>
