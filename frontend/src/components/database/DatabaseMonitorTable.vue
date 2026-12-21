<script setup lang="ts">
import { Button } from '@/components/ui/button'
import StatusBadge from '@/components/common/StatusBadge.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { computed } from 'vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { DatabaseMonitor } from '@/api/generated/types.gen'
import { formatUnixSeconds } from '@/utils/dateDisplay'

const props = defineProps<{ items: DatabaseMonitor[]; loading: boolean; busy: boolean; now: number; unavailable: boolean; timezone: string; remove: (item: DatabaseMonitor) => Promise<boolean> }>()
defineEmits<{ edit: [item: DatabaseMonitor]; toggle: [item: DatabaseMonitor] }>()
const labels = { healthy: '端口可达', suspect: '异常待确认', down: '连接不可用', recovering: '恢复确认中', unknown: '状态未知', paused: '已暂停' }
const rows = computed(() => props.items.map(item => ({ ...item, state: !item.enabled ? 'paused' as const
  : props.unavailable || item.last_checked_at === null || props.now - item.last_checked_at > 180 ? 'unknown' as const : item.state })))
const columns = [
  { key: 'c0', title: '名称', align: 'left' }, { key: 'c1', title: 'IP 地址', className: 'code-column', align: 'left' },
  { key: 'c2', className: 'code-column', title: '端口', align: 'right' }, { key: 'c3', title: '状态', align: 'center' },
  { key: 'c4', title: '最近检测', align: 'left' }, { key: 'c5', title: '故障开始', align: 'left' },
  { key: 'c6', title: '持续时长', align: 'right' }, { key: 'c7', title: '最近失败原因', align: 'left' },
  { key: 'c8', title: '操作', align: 'center', width: 200, fixed: 'right' },
] as const
function duration(value: number | null) {
  if (value === null) return '—'
  const seconds = Math.max(0, Math.floor(props.now - value))
  return seconds < 60 ? `${seconds} 秒` : seconds < 3600 ? `${Math.floor(seconds / 60)} 分钟` : `${Math.floor(seconds / 3600)} 小时 ${Math.floor(seconds % 3600 / 60)} 分钟`
}
</script>

<template>
  <AppReportTable :columns="columns" :items="rows" :loading="loading" :total="rows.length" :paginate="false" :row-key="item => item.monitor_id" aria-label="数据库端口监控">
    <template #c0="{ row }">{{ row.name }}</template>
    <template #c1="{ row }">{{ row.ip }}</template>
    <template #c2="{ row }">{{ row.port }}</template>
    <template #c3="{ row }"><StatusBadge :severity="row.state === 'healthy' ? 'success' : row.state === 'down' ? 'error' : ['suspect', 'recovering'].includes(row.state) ? 'warning' : 'default'">{{ labels[row.state] }}</StatusBadge></template>
    <template #c4="{ row }">{{ formatUnixSeconds(row.last_checked_at, timezone) }}</template>
    <template #c5="{ row }">{{ formatUnixSeconds(row.failure_started_at, timezone) }}</template>
    <template #c6="{ row }">{{ duration(row.failure_started_at) }}</template>
    <template #c7="{ row }">{{ row.last_error || '—' }}</template>
    <template #c8="{ row }"><span class="monitor-actions">
      <Button size="sm" variant="outline" :disabled="busy" @click="$emit('edit', row)">编辑</Button>
      <Button size="sm" variant="outline" :disabled="busy" @click="$emit('toggle', row)">{{ row.enabled ? '暂停' : '启用' }}</Button>
      <ConfirmDelete action="删除监控" @confirm="() => remove(row)" :disabled="busy">
        <template #trigger><Button size="sm" variant="secondary" :disabled="busy" :aria-label="`删除监控 ${row.name}`">删除</Button></template>
        删除“{{ row.name }}”后将停止检测，故障历史会保留。
      </ConfirmDelete>
    </span></template>
    <template #empty>暂无监控目标，点击“添加监控”开始。</template>
  </AppReportTable>
</template>

<style scoped>
.monitor-actions { display:inline-flex; gap:var(--space-2); white-space:nowrap; }
</style>
