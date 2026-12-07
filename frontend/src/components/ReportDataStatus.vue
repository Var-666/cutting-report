<script setup lang="ts">
import type { ReportDataMeta } from '../api/generated/types.gen'
import { computed } from 'vue'
import { NButton } from 'naive-ui'
import { formatChineseDateTime } from '../utils/dateDisplay'

type SnapshotState = Partial<Pick<ReportDataMeta, 'stale' | 'refreshing' | 'refresh_failed'>> & {
  data_as_of?: string | null
}
const props = defineProps<{
  meta?: { report_data?: SnapshotState | null } | null
  busy?: boolean
  statusOnly?: boolean
  showDataTime?: boolean
}>()
defineEmits<{ refresh: [] }>()

const status = computed(() => props.meta?.report_data)
const visible = computed(() => {
  const data = status.value
  return data && (data.stale || data.refresh_failed || (props.statusOnly ? props.showDataTime && data.data_as_of : data.refreshing))
})
</script>

<template>
  <div v-if="status && visible" class="report-data-status" :class="{ 'report-data-status--summary': statusOnly }" role="status">
    <template v-if="statusOnly">
      <span v-if="status.refresh_failed || status.stale">{{ status.refresh_failed ? '刷新失败' : '显示上次数据' }}</span>
      <span v-if="status.data_as_of"><template v-if="status.refresh_failed || status.stale"> · </template>数据截至 {{ formatChineseDateTime(status.data_as_of, '未知', 'Asia/Shanghai') }}</span>
    </template>
    <NButton v-else size="tiny" quaternary :type="status.stale || status.refresh_failed ? 'warning' : 'default'"
      :loading="busy" :disabled="busy" @click="$emit('refresh')">
      {{ status.refresh_failed && !status.refreshing ? '重试刷新' : '刷新' }}
    </NButton>
  </div>
</template>

<style scoped>
.report-data-status--summary { color:var(--text-color-2); font-size:var(--font-auxiliary); line-height:1.5; }
</style>
