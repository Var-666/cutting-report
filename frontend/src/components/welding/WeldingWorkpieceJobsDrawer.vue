<script setup lang="ts">
import type { WeldingWorkpieceJobs } from '@/api/generated/types.gen'
import type { WeldingQuery } from '@/types/welding'
import { computed, ref, shallowRef, watch } from 'vue'
import { NDrawer, NDrawerContent } from 'naive-ui'
import { getWeldingWorkpieceJobs } from '@/api/welding'
import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import type { ApiError } from '@/types/api'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import WeldingTable from './WeldingTable.vue'

const props = defineProps<{
  lineId: string
  query: WeldingQuery
  serial: string
  snapshotVersion?: string | null
  reportBusy: boolean
}>()
const emit = defineEmits<{ close: []; refreshReport: [] }>()
const page = ref(1)
const pageSize = 10
const { data, isFetching: loading, error, refetch } = useQuery<WeldingWorkpieceJobs, ApiError>({
  queryKey: computed(() => ['welding', props.lineId, 'jobs-by-serial', props.query, props.serial, props.snapshotVersion, page.value]),
  queryFn: ({ signal }) => getWeldingWorkpieceJobs(
    props.lineId, props.query, props.serial, page.value, pageSize, signal, props.snapshotVersion,
  ),
}, queryClient)
const result = shallowRef(data.value)
const shownPage = ref(1)
watch(data, value => {
  if (!value) return
  result.value = value
  shownPage.value = page.value
})
const waitingForReport = computed(() => props.reportBusy && error.value?.code === 'workpiece_snapshot_changed')

function resolveError() {
  if (error.value?.code === 'workpiece_snapshot_changed') emit('refreshReport')
  else return refetch()
}
</script>

<template>
  <NDrawer :show="true" width="min(1120px, 100vw)" aria-label="工件焊接作业" @update:show="value => { if (!value) emit('close') }">
    <NDrawerContent title="工件焊接作业" :native-scrollbar="false" closable>
      <p class="workpiece-serial">工件流水号 {{ serial }}</p>
      <ReportDataStatus class="workpiece-serial" status-only show-data-time :meta="{ report_data: result?.report_data }" />
      <ReportPanelState v-if="error" type="error" title="读取作业失败"
        :message="waitingForReport ? `${error.message}。报表正在读取，请稍候。` : error.message"
        :action-label="waitingForReport || error.status === 422 ? '' : error.code === 'workpiece_snapshot_changed' ? '刷新报表' : '重试'"
        @action="resolveError" />
      <ReportPanelState v-if="loading && !result" type="loading" title="正在读取焊接作业" />
      <ReportPanelState v-else-if="!error && result && !result.items.length" title="当前条件下暂无焊接作业" />
      <WeldingTable v-if="result?.items.length" :items="result.items" :total="result.total"
        :page="shownPage" :page-size="pageSize" :loading="loading" @page="page = $event" />
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.workpiece-serial { margin:0 0 var(--space-4); color:var(--text-color-2); overflow-wrap:anywhere; }
</style>
