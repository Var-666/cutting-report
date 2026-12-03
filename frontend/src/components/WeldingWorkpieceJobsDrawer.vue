<script setup lang="ts">
import type { WeldingWorkpieceJobs } from '../api/generated/types.gen'
import type { WeldingQuery } from '../types/welding'
import { ref, shallowRef, watch } from 'vue'
import { NDrawer, NDrawerContent } from 'naive-ui'
import { getWeldingWorkpieceJobs } from '../api/welding'
import { toError } from '../utils/errors'
import ReportPanelState from './ReportPanelState.vue'
import WeldingTable from './WeldingTable.vue'

const props = defineProps<{ lineId: string; query: WeldingQuery; serial: string }>()
const emit = defineEmits<{ close: [] }>()
const page = ref(1)
const retry = ref(0)
const pageSize = 10
const result = shallowRef<WeldingWorkpieceJobs>()
const loading = ref(true)
const error = ref('')

watch([page, retry], async ([requestedPage], _previous, onCleanup) => {
  const controller = new AbortController()
  const { signal } = controller
  onCleanup(() => controller.abort())
  loading.value = true
  error.value = ''
  try {
    const value = await getWeldingWorkpieceJobs(props.lineId, {
      ...props.query, serial_number: props.serial, page: requestedPage, page_size: pageSize,
    }, signal)
    if (!signal.aborted) result.value = value
  } catch (caught) {
    if (!signal.aborted) error.value = toError(caught).message
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <NDrawer :show="true" width="min(1120px, 100vw)" aria-label="工件焊接作业" @update:show="value => { if (!value) emit('close') }">
    <NDrawerContent title="工件焊接作业" :native-scrollbar="false" closable>
      <p class="workpiece-serial">工件流水号 {{ serial }}</p>
      <ReportPanelState v-if="error" type="error" title="读取作业失败" :message="error" action-label="重试" @action="retry++" />
      <ReportPanelState v-else-if="loading && !result" type="loading" title="正在读取焊接作业" />
      <ReportPanelState v-else-if="!result?.items.length" title="当前条件下暂无焊接作业" />
      <WeldingTable v-else kind="jobs" production :items="result.items" :total="result.total"
        :page="page" :page-size="pageSize" :loading="loading" @page="page = $event" />
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.workpiece-serial { margin:0 0 var(--space-4); color:var(--text-color-2); overflow-wrap:anywhere; }
</style>
